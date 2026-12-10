from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import yaml

from citadelle.configuration import validate_config
from citadelle.errors import CitadelleError
from citadelle.secrets import (
    VAULTWARDEN_PASSWORD_HASHER,
    empty_secrets,
    generate_internal_secrets,
    import_env_secrets,
    missing_secret_paths,
)

ROOT = Path(__file__).resolve().parents[1]


class SecretTests(unittest.TestCase):
    def test_import_preserves_equals_in_values_and_leaves_absent_empty(self) -> None:
        config = yaml.safe_load((ROOT / "citadelle.example.yml").read_text())
        config = validate_config(config)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "nextcloud").mkdir()
            (root / "nextcloud/nextcloud-db.env").write_text(
                "MYSQL_ROOT_PASSWORD=root=secret\nMYSQL_PASSWORD=db-secret\n",
                encoding="utf-8",
            )
            destination = root / "citadelle.secrets.yml"
            imported, _ = import_env_secrets(config, root, destination)
            data = yaml.safe_load(destination.read_text(encoding="utf-8"))
            self.assertIn("nextcloud.database_root_password", imported)
            self.assertEqual(data["secrets"]["nextcloud"]["database_root_password"], "root=secret")
            self.assertEqual(data["secrets"]["vaultwarden"]["admin_access_token"], "")
            self.assertEqual(data["secrets"]["vaultwarden"]["admin_token_hash"], "")

    def test_vaultwarden_credentials_are_generated_as_argon2(self) -> None:
        config = yaml.safe_load((ROOT / "citadelle.example.yml").read_text())
        config = validate_config(config)
        secrets = empty_secrets(config)
        generated = generate_internal_secrets(secrets, config)
        vaultwarden = secrets["secrets"]["vaultwarden"]

        self.assertIn("vaultwarden.admin_access_token", generated)
        self.assertIn("vaultwarden.admin_token_hash", generated)
        self.assertTrue(vaultwarden["admin_token_hash"].startswith("$argon2id$"))
        self.assertTrue(
            VAULTWARDEN_PASSWORD_HASHER.verify(
                vaultwarden["admin_token_hash"], vaultwarden["admin_access_token"]
            )
        )

    def test_vaultwarden_hash_must_match_the_access_token(self) -> None:
        config = yaml.safe_load((ROOT / "citadelle.example.yml").read_text())
        config = validate_config(config)
        secrets = empty_secrets(config)
        secrets["secrets"]["vaultwarden"] = {
            "admin_access_token": "wrong token",
            "admin_token_hash": VAULTWARDEN_PASSWORD_HASHER.hash("right token"),
        }
        with self.assertRaisesRegex(CitadelleError, "does not match"):
            missing_secret_paths(config, secrets)

    def test_vaultwarden_hash_with_non_ascii_character_is_rejected_cleanly(self) -> None:
        config = yaml.safe_load((ROOT / "citadelle.example.yml").read_text())
        config = validate_config(config)
        secrets = empty_secrets(config)
        secrets["secrets"]["vaultwarden"] = {
            "admin_access_token": "token",
            "admin_token_hash": "\ufeff$argon2id$invalid",
        }
        with self.assertRaisesRegex(CitadelleError, "is invalid"):
            missing_secret_paths(config, secrets)

    def test_imported_vaultwarden_argon2_hash_keeps_its_semantics(self) -> None:
        config = yaml.safe_load((ROOT / "citadelle.example.yml").read_text())
        config = validate_config(config)
        token_hash = VAULTWARDEN_PASSWORD_HASHER.hash("external token")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "vaultwarden").mkdir()
            (root / "vaultwarden/vaultwarden.env").write_text(
                f"ADMIN_TOKEN='{token_hash}'\n", encoding="utf-8"
            )
            destination = root / "citadelle.secrets.yml"
            imported, _ = import_env_secrets(config, root, destination)
            data = yaml.safe_load(destination.read_text(encoding="utf-8"))

        self.assertIn("vaultwarden.admin_token_hash", imported)
        self.assertEqual(data["secrets"]["vaultwarden"]["admin_token_hash"], token_hash)
        self.assertEqual(data["secrets"]["vaultwarden"]["admin_access_token"], "")

    def test_new_mcp_password_is_created_during_install(self) -> None:
        config = yaml.safe_load((ROOT / "citadelle.example.yml").read_text())
        config["services"]["mcp"]["enabled"] = True
        config["services"]["mcp"]["endpoint"] = "http://10.8.0.1:8083"
        config = validate_config(config)
        secrets = empty_secrets(config)
        missing = missing_secret_paths(config, secrets)
        self.assertNotIn("mcp.nextcloud_app_password", missing)

    def test_adopt_requires_existing_wireguard_private_key(self) -> None:
        config = yaml.safe_load((ROOT / "citadelle.example.yml").read_text())
        config["instance"]["deployment"] = "adopt"
        config = validate_config(config)
        missing = missing_secret_paths(config, empty_secrets(config))
        self.assertIn("wireguard.server_private_key", missing)

    def test_authenticated_system_mail_requires_an_external_password(self) -> None:
        config = yaml.safe_load((ROOT / "citadelle.example.yml").read_text())
        config["mail"]["system"] = {
            "enabled": True,
            "sender": "nextcloud@example.test",
            "smtp": {
                "host": "smtp.example.test",
                "port": 587,
                "security": "auto",
                "authentication": True,
                "username": "system@example.test",
            },
        }
        config = validate_config(config)
        missing = missing_secret_paths(config, empty_secrets(config))
        self.assertIn("mail.system.smtp_password", missing)

    def test_unauthenticated_system_mail_does_not_require_a_password(self) -> None:
        config = yaml.safe_load((ROOT / "citadelle.example.yml").read_text())
        config["mail"]["system"] = {
            "enabled": True,
            "sender": "nextcloud@example.test",
            "smtp": {
                "host": "smtp.example.test",
                "port": 25,
                "security": "auto",
                "authentication": False,
                "username": None,
            },
        }
        config = validate_config(config)
        missing = missing_secret_paths(config, empty_secrets(config))
        self.assertNotIn("mail.system.smtp_password", missing)


if __name__ == "__main__":
    unittest.main()
