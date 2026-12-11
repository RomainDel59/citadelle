from __future__ import annotations

import hashlib
import json
import shlex
import tempfile
import unittest
from pathlib import Path

import yaml

from citadelle.configuration import validate_config
from citadelle.errors import CitadelleError
from citadelle.generator import generate_bundle
from citadelle.secrets import (
    VAULTWARDEN_PASSWORD_HASHER,
    empty_secrets,
    generate_internal_secrets,
    missing_secret_paths,
)
from citadelle.versions import load_versions
from citadelle.wireguard import generate_private_key

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = load_versions()


def example() -> dict:
    return yaml.safe_load((ROOT / "citadelle.example.yml").read_text(encoding="utf-8"))


class ConfigurationTests(unittest.TestCase):
    def test_example_is_valid(self) -> None:
        validate_config(example())

    def test_duplicate_endpoint_is_rejected(self) -> None:
        config = example()
        config["services"]["uptime_kuma"] = {
            "enabled": True,
            "endpoint": config["services"]["nextcloud"]["endpoint"],
        }
        with self.assertRaisesRegex(CitadelleError, "same URL"):
            validate_config(config)

    def test_https_is_rejected_when_tls_is_off(self) -> None:
        config = example()
        config["services"]["nextcloud"]["endpoint"] = "https://cloud.example.test"
        with self.assertRaisesRegex(CitadelleError, "TLS is disabled"):
            validate_config(config)

    def test_paths_with_shell_special_characters_are_rejected(self) -> None:
        for key, value in (
            ("directory", "/opt/l'installation"),
            ("data_directory", "/srv/my data"),
            ("required_mounts", ["/srv/$data"]),
        ):
            with self.subTest(key=key):
                config = example()
                config["installation"][key] = value
                with self.assertRaisesRegex(CitadelleError, "may only contain"):
                    validate_config(config)

    def test_enabled_service_requires_an_endpoint(self) -> None:
        config = example()
        config["services"]["nextcloud"]["endpoint"] = None
        with self.assertRaisesRegex(CitadelleError, "nextcloud.endpoint is required"):
            validate_config(config)

    def test_disabled_service_may_omit_its_endpoint(self) -> None:
        config = example()
        config["services"]["mcp"]["enabled"] = False
        config["services"]["mcp"]["endpoint"] = None
        validate_config(config)

    def test_endpoint_with_invalid_port_is_rejected(self) -> None:
        for port in ("abc", "70000", "0"):
            with self.subTest(port=port):
                config = example()
                config["services"]["nextcloud"]["endpoint"] = f"http://10.8.0.1:{port}"
                with self.assertRaisesRegex(CitadelleError, "invalid port"):
                    validate_config(config)

    def test_tls_mode_requiring_public_web_ports_is_rejected(self) -> None:
        config = example()
        config["access"]["tls"] = {"mode": "automatic"}
        with self.assertRaisesRegex(CitadelleError, "automatic"):
            validate_config(config)

    def test_infomaniak_caddy_module_is_pinned(self) -> None:
        config = example()
        config["access"]["tls"] = {"mode": "dns", "dns_provider": "infomaniak"}
        for service in config["services"].values():
            if service.get("endpoint"):
                service["endpoint"] = service["endpoint"].replace("http://", "https://")
        config = validate_config(config)
        secrets = empty_secrets(config)
        secrets["secrets"]["dns"]["api_token"] = "test-token"
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            dockerfile = (destination / "services/caddy/Dockerfile").read_text()

        self.assertIn(
            f"--with github.com/caddy-dns/infomaniak@{VERSIONS['caddy_dns_modules']['infomaniak']}",
            dockerfile,
        )

    def test_generate_only_replaces_a_previous_bundle(self) -> None:
        config = validate_config(example())
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            unrelated = Path(temporary) / "project"
            unrelated.mkdir()
            (unrelated / "citadelle.yml").write_text("kept\n")
            with self.assertRaisesRegex(CitadelleError, "is not a Citadelle bundle"):
                generate_bundle(config, secrets, unrelated)
            self.assertEqual((unrelated / "citadelle.yml").read_text(), "kept\n")

            a_file = Path(temporary) / "file"
            a_file.write_text("kept\n")
            with self.assertRaisesRegex(CitadelleError, "is not a Citadelle bundle"):
                generate_bundle(config, secrets, a_file)

            empty = Path(temporary) / "empty"
            empty.mkdir()
            generate_bundle(config, secrets, empty)
            (empty / "stale").write_text("removed\n")
            generate_bundle(config, secrets, empty)
            self.assertFalse((empty / "stale").exists())
            self.assertTrue((empty / "manifest.json").is_file())

    def test_generate_example_bundle(self) -> None:
        config = validate_config(example())
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            manifest = generate_bundle(config, secrets, destination)
            self.assertIn("services/nextcloud/compose.yml", manifest["files"])
            self.assertIn("services/caddy/Caddyfile", manifest["files"])
            self.assertIn("RECOVERY.md", manifest["files"])
            self.assertIn("POST_INSTALL.md", manifest["files"])
            self.assertIn("host/docker-daemon.json", manifest["files"])
            self.assertIn("host/citadelle-firewall.nft", manifest["files"])
            self.assertIn("host/citadelle-dnsmasq.conf", manifest["files"])
            self.assertNotIn("services/uptime-kuma/compose.yml", manifest["files"])
            self.assertNotIn("services/nextcloud-mcp-server/compose.yml", manifest["files"])
            caddy = (destination / "services/caddy/Caddyfile").read_text()
            caddy_dockerfile = (destination / "services/caddy/Dockerfile").read_text()
            compose = (destination / "services/caddy/compose.yml").read_text()
            nextcloud_compose = (destination / "services/nextcloud/compose.yml").read_text()
            installer = (destination / "scripts/install.sh").read_text()
            nextcloud_configurer = (
                destination / "scripts/configure-nextcloud.sh"
            ).read_text()
            verifier = (destination / "scripts/verify.sh").read_text()
            recovery = (destination / "RECOVERY.md").read_text()
            post_install = (destination / "POST_INSTALL.md").read_text()
            checksums = (destination / "SHA256SUMS").read_text()
            self.assertIn("http://10.8.0.1:8080", caddy)
            self.assertIn(f"FROM {VERSIONS['images']['caddy']}", caddy_dockerfile)
            self.assertIn(f"image: {VERSIONS['images']['nextcloud']}", nextcloud_compose)
            self.assertIn(f"image: {VERSIONS['images']['mariadb']}", nextcloud_compose)
            self.assertIn('"8080:8080"', compose)
            self.assertNotIn('"10.8.0.1:8080:8080"', compose)
            self.assertLess(
                installer.index("this session does not go through"),
                installer.index("apt-get install -y dnsmasq nftables"),
            )
            self.assertIn(
                "sudo --preserve-env=SSH_CONNECTION /bin/sh ./scripts/install.sh",
                installer,
            )
            self.assertNotIn("grep -Eq", nextcloud_configurer)
            self.assertNotIn("grep -Fq", nextcloud_configurer)
            self.assertIn(
                "INSTALLATION_COMPLETE_FILE=/etc/citadelle/installation-complete", installer
            )
            self.assertIn('install -m 0600 /dev/null "$INSTALLATION_COMPLETE_FILE"', installer)
            for rootless_script in (installer, nextcloud_configurer, verifier):
                self.assertIn('runuser --user "$SERVICE_USER"', rootless_script)
                self.assertNotIn("machinectl", rootless_script)
            self.assertLess(
                installer.index(
                    'install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0700 '
                    '"$SERVICE_HOME/.config"'
                ),
                installer.index("dockerd-rootless-setuptool.sh install"),
            )
            self.assertLess(
                installer.index("systemctl restart citadelle-firewall.service"),
                installer.index("run_compose nextcloud"),
            )
            self.assertIn("table inet citadelle_check_$$", installer)
            self.assertIn("docker compose up -d --pull missing", installer)
            self.assertIn("docker compose up -d --pull missing --build", installer)
            self.assertIn("run_compose_build caddy", installer)
            cleanup = "docker image prune --all --force"
            self.assertIn(cleanup, installer)
            self.assertLess(
                installer.index('"$BUNDLE_DIR/scripts/verify.sh"'),
                installer.index(cleanup),
            )
            self.assertIn("cleanup of unused Docker images failed", installer)
            self.assertIn('attempt" -le 360', nextcloud_configurer)
            self.assertIn("READINESS_RETRY_SECONDS=5", verifier)
            self.assertIn("READINESS_TIMEOUT_SECONDS=600", verifier)
            self.assertIn("wait_before_readiness_retry", verifier)
            self.assertIn("does not respond correctly after 10 minutes", verifier)
            self.assertIn("RESTIC_REPOSITORY=/mnt/backup/restic", recovery)
            self.assertIn("INSTANCE_TAG=instance-citadelle", recovery)
            self.assertIn("INSTALL_DIR=/opt/citadelle", recovery)
            self.assertIn("DATA_DIR=/srv/citadelle", recovery)
            self.assertIn("restic restore", recovery)
            self.assertIn("maintenance:data-fingerprint", recovery)
            self.assertIn("Never restore directly to `/`", recovery)
            self.assertIn("Create the first account", post_install)
            self.assertIn("signups_allowed` to `false", post_install)
            self.assertIn("  manifest.json\n", checksums)
            self.assertIn("  RECOVERY.md\n", checksums)
            self.assertIn("  scripts/install.sh\n", checksums)
            self.assertIn("sha256sum --check --strict --quiet SHA256SUMS", installer)
            self.assertIn("unexpected file in the bundle", installer)
            self.assertLess(installer.index("verify_bundle"), installer.index("id -u"))
            self.assertIn('find "$BUNDLE_DIR" -type d -exec chmod 0700', installer)
            self.assertIn('find "$BUNDLE_DIR" -type f -exec chmod 0600', installer)
            self.assertIn('chmod 0600 "$INSTALL_DIR/$relative_file"', installer)
            self.assertIn("still contains secrets", installer)
            self.assertLess(installer.index("verify_bundle\n"), installer.index("harden_bundle\n"))
            self.assertLess(installer.index("harden_bundle\n"), installer.index("apt-get"))

            for line in checksums.splitlines():
                digest, relative = line.split("  ", 1)
                self.assertEqual(
                    digest,
                    hashlib.sha256((destination / relative).read_bytes()).hexdigest(),
                )

    def test_occ_arguments_are_preserved_with_spaces_and_special_characters(self) -> None:
        config = example()
        config["installation"]["service_uid"] = 1001
        config["services"]["appapi"]["enabled"] = True
        config["services"]["mcp"].update(
            {"enabled": True, "endpoint": "http://10.8.0.1:8082"}
        )
        config["mail"]["accounts"] = [
            {
                "id": "special",
                "email": "special@example.test",
                "display_name": "Jane O'Connor & Co",
                "imap": {
                    "host": "imap.example.test",
                    "port": 993,
                    "security": "ssl",
                    "username": "special@example.test",
                },
                "smtp": {
                    "host": "smtp.example.test",
                    "port": 465,
                    "security": "ssl",
                    "username": "special@example.test",
                },
            }
        ]
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)
        password = "pa ss'$&;word"
        secrets["secrets"]["mail"]["accounts"]["special"] = {
            "imap_password": password,
            "smtp_password": password,
        }

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            script = (destination / "scripts/configure-nextcloud.sh").read_text()

        self.assertIn('/usr/bin/docker "$@"', script)
        self.assertIn('/var/www/html/occ "$@"', script)
        self.assertNotIn("$*", script)
        self.assertIn(shlex.quote("Jane O'Connor & Co"), script)
        self.assertIn(shlex.quote(password), script)
        self.assertIn('service_docker exec -e "NC_PASS=$ADMIN_PASSWORD"', script)

    def test_system_mail_is_configured_and_verified(self) -> None:
        config = example()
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
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)
        password = "smtp pa ss'$&;word"
        secrets["secrets"]["mail"]["system"]["smtp_password"] = password

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            script = (destination / "scripts/configure-nextcloud.sh").read_text()
            verifier = (destination / "scripts/verify.sh").read_text()

        self.assertIn("SYSTEM_SMTP_PASSWORD=" + shlex.quote(password), script)
        self.assertIn("mail_from_address --value=nextcloud", script)
        self.assertIn("mail_domain --value=example.test", script)
        self.assertIn("mail_smtphost --value=smtp.example.test", script)
        self.assertIn("mail_smtpport --type=integer --value=587", script)
        self.assertIn("mail_smtpsecure --value=''", script)
        self.assertIn('mail_smtppassword --value="$SYSTEM_SMTP_PASSWORD"', script)
        self.assertIn("the system mail SMTP server is incorrect", verifier)
        self.assertIn("the system mail SMTP password is missing", verifier)

    def test_system_mail_supports_implicit_tls_without_authentication(self) -> None:
        config = example()
        config["mail"]["system"] = {
            "enabled": True,
            "sender": "nextcloud@example.test",
            "smtp": {
                "host": "smtp.example.test",
                "port": 465,
                "security": "ssl",
                "authentication": False,
                "username": None,
            },
        }
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            script = (destination / "scripts/configure-nextcloud.sh").read_text()

        self.assertIn("mail_smtpsecure --value=ssl", script)
        self.assertIn("mail_smtpauth --type=boolean --value=false", script)
        self.assertIn("config:system:delete mail_smtppassword", script)

    def test_bookmarks_is_managed_from_the_nextcloud_app_store(self) -> None:
        config = example()
        config["services"]["nextcloud"]["applications"]["bookmarks"]["enabled"] = True
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            script = (destination / "scripts/configure-nextcloud.sh").read_text()
            verifier = (destination / "scripts/verify.sh").read_text()

        self.assertIn("occ app:install bookmarks", script)
        self.assertIn("occ app:enable bookmarks", script)
        self.assertNotIn("occ app:disable bookmarks", script)
        self.assertIn("Nextcloud Bookmarks is not enabled", verifier)

    def test_disabled_bookmarks_is_disabled_without_deleting_data(self) -> None:
        config = validate_config(example())
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            script = (destination / "scripts/configure-nextcloud.sh").read_text()
            verifier = (destination / "scripts/verify.sh").read_text()

        self.assertIn("occ app:disable bookmarks", script)
        self.assertNotIn("occ app:remove bookmarks", script)
        self.assertIn("Nextcloud Bookmarks should be disabled", verifier)

    def test_calendar_contacts_and_photos_are_managed(self) -> None:
        config = example()
        applications = config["services"]["nextcloud"]["applications"]
        for application in ("calendar", "contacts", "photos"):
            applications[application]["enabled"] = True
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            script = (destination / "scripts/configure-nextcloud.sh").read_text()
            verifier = (destination / "scripts/verify.sh").read_text()

        self.assertIn("occ app:install calendar", script)
        self.assertIn("occ app:install contacts", script)
        self.assertIn("occ app:enable photos", script)
        self.assertNotIn("occ app:install photos", script)
        self.assertIn("Nextcloud Calendar is not enabled", verifier)
        self.assertIn("Nextcloud Contacts is not enabled", verifier)
        self.assertIn("Nextcloud Photos is not enabled", verifier)

    def test_arbitrary_nextcloud_applications_can_be_kept_disabled(self) -> None:
        config = example()
        config["services"]["nextcloud"]["disabled_applications"] = [
            "dashboard",
            "weather_status",
        ]
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            script = (destination / "scripts/configure-nextcloud.sh").read_text()
            verifier = (destination / "scripts/verify.sh").read_text()

        self.assertIn("occ app:disable dashboard", script)
        self.assertIn("occ app:disable weather_status", script)
        self.assertIn("Nextcloud dashboard is missing", script)
        self.assertIn("Nextcloud dashboard should be disabled", verifier)

    def test_protected_nextcloud_applications_cannot_be_disabled(self) -> None:
        for application in (
            "cloud_federation_api",
            "federatedfilesharing",
            "lookup_server_connector",
        ):
            with self.subTest(application=application):
                config = example()
                config["services"]["nextcloud"]["disabled_applications"] = [application]
                with self.assertRaisesRegex(CitadelleError, "cannot be disabled"):
                    validate_config(config)

    def test_explicitly_enabled_nextcloud_application_cannot_be_disabled(self) -> None:
        config = example()
        config["services"]["nextcloud"]["applications"]["photos"]["enabled"] = True
        config["services"]["nextcloud"]["disabled_applications"] = ["photos"]
        with self.assertRaisesRegex(CitadelleError, "both enabled and disabled"):
            validate_config(config)

    def test_mail_cannot_be_disabled_by_the_generic_policy(self) -> None:
        config = example()
        config["services"]["nextcloud"]["disabled_applications"] = ["mail"]
        with self.assertRaisesRegex(CitadelleError, "Mail is managed by Citadelle"):
            validate_config(config)

    def test_disabled_system_mail_rejects_residual_settings(self) -> None:
        config = example()
        config["mail"]["system"]["sender"] = "nextcloud@example.test"
        with self.assertRaisesRegex(CitadelleError, "must be null"):
            validate_config(config)

    def test_vaultwarden_argon2_token_is_literal_in_env_file(self) -> None:
        config = validate_config(example())
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)
        access_token = "vaultwarden admin access token"
        token_hash = VAULTWARDEN_PASSWORD_HASHER.hash(access_token)
        secrets["secrets"]["vaultwarden"] = {
            "admin_access_token": access_token,
            "admin_token_hash": token_hash,
        }

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            env_file = (destination / "services/vaultwarden/vaultwarden.env").read_text()

        self.assertIn(f"ADMIN_TOKEN='{token_hash}'", env_file)
        self.assertNotIn(access_token, env_file)

    def test_env_file_values_are_literal_for_docker_compose(self) -> None:
        config = example()
        config["access"]["tls"] = {"mode": "dns", "dns_provider": "infomaniak"}
        config["services"]["mcp"]["enabled"] = True
        config["services"]["mcp"]["endpoint"] = "http://10.8.0.1:8083"
        config["services"]["appapi"]["enabled"] = True
        config["installation"]["service_uid"] = 1001
        for service in config["services"].values():
            if service.get("endpoint"):
                service["endpoint"] = service["endpoint"].replace("http://", "https://")
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)
        tricky = "pa$word ${HOME} it's # not a comment"
        root = secrets["secrets"]
        root["dns"]["api_token"] = tricky
        root["nextcloud"]["admin_password"] = tricky
        root["nextcloud"]["database_password"] = tricky
        root["mcp"]["nextcloud_app_password"] = tricky
        quoted = "'pa$word ${HOME} it\\'s # not a comment'"

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            services = destination / "services"
            env_files = {
                name: (services / name).read_text()
                for name in (
                    "caddy/caddy.env",
                    "nextcloud/nextcloud.env",
                    "nextcloud/nextcloud-db.env",
                    "nextcloud/appapi-harp.env",
                    "nextcloud-mcp-server/nextcloud-mcp-server.env",
                )
            }

        self.assertIn(f"DNS_API_TOKEN={quoted}\n", env_files["caddy/caddy.env"])
        self.assertIn(
            f"NEXTCLOUD_ADMIN_PASSWORD={quoted}\n", env_files["nextcloud/nextcloud.env"]
        )
        self.assertIn(f"MYSQL_PASSWORD={quoted}\n", env_files["nextcloud/nextcloud-db.env"])
        self.assertIn(
            f"NEXTCLOUD_PASSWORD={quoted}\n",
            env_files["nextcloud-mcp-server/nextcloud-mcp-server.env"],
        )
        for name, content in env_files.items():
            for line in filter(None, content.splitlines()):
                key, _, value = line.partition("=")
                if key not in {"MYSQL_HOST", "MYSQL_DATABASE", "MYSQL_USER", "OVERWRITEPROTOCOL"}:
                    self.assertTrue(
                        value.startswith("'") and value.endswith("'"), f"{name}: {line}"
                    )

    def test_missing_mcp_password_stays_empty_in_env_file(self) -> None:
        config = example()
        config["services"]["mcp"]["enabled"] = True
        config["services"]["mcp"]["endpoint"] = "http://10.8.0.1:8083"
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            env_file = (
                destination / "services/nextcloud-mcp-server/nextcloud-mcp-server.env"
            ).read_text()

        self.assertIn("NEXTCLOUD_PASSWORD=\n", env_file)

    def test_vaultwarden_overrides_are_removed_and_verified(self) -> None:
        config = validate_config(example())
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            installer = (destination / "scripts/install.sh").read_text()
            verifier = (destination / "scripts/verify.sh").read_text()
            helper = (destination / "scripts/configure-vaultwarden.py").read_text()

        self.assertIn("configure-vaultwarden.py\" clean", installer)
        self.assertIn('{"admin_token", "signups_allowed"}', helper)
        self.assertIn("SIGNUPS_ALLOWED", verifier)
        self.assertIn("VAULTWARDEN_ADMIN_TOKEN_HASH", verifier)

    def test_uptime_kuma_documents_admin_creation(self) -> None:
        config = example()
        config["services"]["uptime_kuma"] = {
            "enabled": True,
            "purge": False,
            "endpoint": "http://10.8.0.1:8082",
        }
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            post_install = (destination / "POST_INSTALL.md").read_text()

        self.assertIn("## Uptime Kuma", post_install)
        self.assertIn("http://10.8.0.1:8082", post_install)
        self.assertIn("Create the administrator account", post_install)
        self.assertIn("the account is kept as it is", post_install)
        self.assertIn("HTTP monitor named `Nextcloud`", post_install)
        self.assertIn("unless it already\nexists", post_install)
        self.assertIn("http://nextcloud:80/status.php", post_install)
        self.assertIn("It does not test", post_install)

    def test_enabled_mcp_documents_client_connection(self) -> None:
        config = example()
        config["services"]["mcp"].update(
            {"enabled": True, "endpoint": "http://10.8.0.1:8083"}
        )
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            post_install = (destination / "POST_INSTALL.md").read_text()

        self.assertIn("## Nextcloud MCP client", post_install)
        self.assertIn("http://10.8.0.1:8083/mcp", post_install)
        self.assertIn("claude mcp add --transport http nextcloud", post_install)
        self.assertIn("claude mcp list", post_install)
        self.assertIn("It must not be given to the MCP", post_install)

    def test_docker_daemon_configuration_is_generated(self) -> None:
        config = validate_config(example())
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            daemon = json.loads((destination / "host/docker-daemon.json").read_text())
            script = (destination / "scripts/install.sh").read_text()

        self.assertEqual(daemon["dns"], ["1.1.1.1", "9.9.9.9"])
        self.assertEqual(daemon["log-driver"], "json-file")
        self.assertEqual(daemon["log-opts"], {"max-size": "10m", "max-file": "3"})
        self.assertIn('cmp -s "$GENERATED_DAEMON_FILE" "$DOCKER_DAEMON_FILE"', script)
        self.assertIn("systemctl --user restart docker", script)
        self.assertIn("its previous daemon.json was restored", script)

    def test_firewall_is_replaced_in_one_transaction(self) -> None:
        config = validate_config(example())
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            ruleset = (destination / "host/citadelle-firewall.nft").read_text()
            applier = (destination / "host/citadelle-firewall-apply").read_text()
            installer = (destination / "scripts/install.sh").read_text()

        replacement = "table inet citadelle\ndelete table inet citadelle\n"
        self.assertIn(replacement, ruleset)
        self.assertLess(ruleset.index(replacement), ruleset.index("table inet citadelle {"))
        self.assertNotIn("delete table", applier)
        self.assertIn("'table inet citadelle' 'delete table inet citadelle'", installer)

    def test_docker_packages_are_pinned_held_and_restarted(self) -> None:
        config = validate_config(example())
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            script = (destination / "scripts/install.sh").read_text()
            manifest = json.loads((destination / "manifest.json").read_text())

        packages = VERSIONS["docker_packages"]
        pinned = " ".join(f"{name}={version}" for name, version in packages.items())
        self.assertIn(f"DOCKER_PACKAGES={shlex.quote(pinned)}", script)
        self.assertIn(f"DOCKER_PACKAGE_NAMES={shlex.quote(' '.join(packages))}", script)
        self.assertIn("apt-get install -y $DOCKER_PACKAGES", script)
        self.assertIn(
            "apt-get install -y --allow-change-held-packages $DOCKER_PACKAGES", script
        )
        self.assertIn("apt-mark hold $DOCKER_PACKAGE_NAMES", script)
        self.assertNotIn("apt-get install -y docker-ce ", script)
        self.assertIn("Docker did not restart after its update", script)
        self.assertLess(
            script.index("apt-mark hold $DOCKER_PACKAGE_NAMES"),
            script.index('cmp -s "$GENERATED_DAEMON_FILE" "$DOCKER_DAEMON_FILE"'),
        )
        self.assertEqual(manifest["docker_packages"], packages)

    def test_nextcloud_apps_are_updated(self) -> None:
        config = validate_config(example())
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            script = (destination / "scripts/configure-nextcloud.sh").read_text()

        self.assertIn("occ app:update --all", script)
        self.assertLess(script.index("occ app:install mail"), script.index("occ app:update --all"))

    def test_invalid_docker_dns_is_rejected(self) -> None:
        config = example()
        config["installation"]["docker"]["dns"] = ["dns.example.test"]
        with self.assertRaisesRegex(CitadelleError, "Invalid Docker DNS server"):
            validate_config(config)

    def test_required_mounts_are_checked_before_host_changes(self) -> None:
        config = example()
        config["installation"]["required_mounts"] = ["/srv/citadelle", "/mnt/backup"]
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            script = (destination / "scripts/install.sh").read_text()

        data_check = "findmnt --mountpoint /srv/citadelle"
        backup_check = "findmnt --mountpoint /mnt/backup"
        self.assertIn(data_check, script)
        self.assertIn(backup_check, script)
        self.assertLess(script.index(data_check), script.index("sshd -t"))

    def test_required_mount_must_be_absolute(self) -> None:
        config = example()
        config["installation"]["required_mounts"] = ["mnt/backup"]
        with self.assertRaisesRegex(CitadelleError, "required_mounts"):
            validate_config(config)

    def test_maintenance_runs_updates_after_backup_at_configured_time(self) -> None:
        config = example()
        config["backup"]["enabled"] = True
        config["installation"]["automatic_updates"].update(
            {"enabled": True, "time": "02:00", "automatic_reboot": False}
        )
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            manifest = generate_bundle(config, secrets, destination)
            service = (destination / "host/citadelle-maintenance.service").read_text()
            timer = (destination / "host/citadelle-maintenance.timer").read_text()
            apt_config = (destination / "host/52citadelle-unattended-upgrades").read_text()
            backup_script = (destination / "host/citadelle-backup.sh").read_text()
            backup_service = (
                destination / "host/citadelle-backup.service"
            ).read_text()
            installer = (destination / "scripts/install.sh").read_text()

        self.assertIn("host/citadelle-maintenance.service", manifest["files"])
        self.assertIn("Requires=citadelle-backup.service", service)
        self.assertIn("After=citadelle-backup.service", service)
        self.assertIn("OnCalendar=*-*-* 02:00:00", timer)
        self.assertIn('APT::Periodic::Unattended-Upgrade "0";', apt_config)
        self.assertIn('Unattended-Upgrade::Automatic-Reboot "false";', apt_config)
        self.assertIn("RESTIC_INSTANCE_TAG=instance-citadelle", backup_script)
        self.assertIn("--tag scheduled", backup_script)
        self.assertIn('--tag "citadelle,$RESTIC_INSTANCE_TAG"', backup_script)
        self.assertIn("flock -w 600 9", backup_script)
        self.assertIn("docker compose stop --timeout 60", backup_script)
        self.assertIn("docker stop --timeout 60", backup_script)
        self.assertNotIn("docker stop --time 60", backup_script)
        self.assertIn("recover_after_backup_failure", backup_script)
        self.assertIn('lucarne_volume_path=', backup_script)
        self.assertIn('--exclude "$lucarne_volume_path/downloads"', backup_script)
        self.assertIn('runuser --user "$SERVICE_USER"', backup_script)
        self.assertNotIn("machinectl", backup_script)
        self.assertIn("TimeoutStartSec=infinity", backup_service)
        backup_index = backup_script.index("restic backup")
        restart_index = backup_script.index("restart_stopped_services", backup_index)
        retention_index = backup_script.index("restic forget", restart_index)
        self.assertLess(backup_index, restart_index)
        self.assertLess(restart_index, retention_index)
        self.assertIn("flock -w 600 9", installer)
        self.assertIn("systemctl restart citadelle-maintenance.timer", installer)

    def test_invalid_maintenance_time_is_rejected(self) -> None:
        config = example()
        config["installation"]["automatic_updates"]["time"] = "25:00"
        with self.assertRaisesRegex(CitadelleError, "automatic_updates.time"):
            validate_config(config)

    def test_restic_backup_is_mandatory(self) -> None:
        config = example()
        config["backup"]["enabled"] = False
        with self.assertRaisesRegex(CitadelleError, "backup.enabled"):
            validate_config(config)

    def test_purge_requires_a_disabled_service(self) -> None:
        config = example()
        config["services"]["vaultwarden"]["purge"] = True
        with self.assertRaisesRegex(CitadelleError, "vaultwarden.purge"):
            validate_config(config)

    def test_purge_defaults_to_false(self) -> None:
        config = example()
        for name in ("vaultwarden", "uptime_kuma", "mcp", "appapi", "lucarne"):
            config["services"][name].pop("purge")
        validated = validate_config(config)
        for name in ("vaultwarden", "uptime_kuma", "mcp", "appapi", "lucarne"):
            self.assertFalse(validated["services"][name]["purge"])

    def test_backup_repository_cannot_be_inside_managed_data(self) -> None:
        config = example()
        config["backup"]["repository"] = "/srv/citadelle/restic"
        with self.assertRaisesRegex(CitadelleError, "backup.repository"):
            validate_config(config)

    def test_appapi_purge_requires_lucarne_purge(self) -> None:
        config = example()
        config["services"]["appapi"]["purge"] = True
        with self.assertRaisesRegex(CitadelleError, "lucarne.purge"):
            validate_config(config)

    def test_existing_instance_is_backed_up_before_changes(self) -> None:
        config = example()
        config = validate_config(config)
        secrets = empty_secrets(config)
        secrets["secrets"]["wireguard"]["server_private_key"] = generate_private_key()
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            installer = (destination / "scripts/install.sh").read_text()

        backup = "--tag pre-install"
        first_host_change = 'install -m 0600 "$BUNDLED_WIREGUARD_CONFIG"'
        self.assertIn("docker compose stop", installer)
        self.assertIn("stop_container_for_backup nc_app_lucarne", installer)
        self.assertIn("RESTIC_INSTANCE_TAG=instance-citadelle", installer)
        self.assertIn("--tag citadelle", installer)
        self.assertIn(backup, installer)
        self.assertIn("restart_stopped_projects", installer)
        # A service is recorded before being stopped, so that a partial stop is restarted.
        self.assertLess(
            installer.index('stopped_projects="$project $stopped_projects"'),
            installer.index("&& docker compose stop\""),
        )
        self.assertLess(
            installer.index('stopped_containers="$container $stopped_containers"'),
            installer.index('as_service /usr/bin/docker stop "$container"'),
        )
        recovery_trap = "trap 'recover_after_installation_failure $?' 0"
        clear_trap = "trap - 0 HUP INT TERM"
        self.assertIn(recovery_trap, installer)
        self.assertIn("attempting to restart previously active services", installer)
        self.assertLess(installer.index(backup), installer.index(recovery_trap))
        self.assertLess(
            installer.index('"$BUNDLE_DIR/scripts/verify.sh"', installer.index(recovery_trap)),
            installer.rindex(clear_trap),
        )
        self.assertIn("WireGuard SSH session", installer)
        self.assertIn("managed_volume_paths", installer)
        self.assertIn("for managed_container in caddy nc_app_lucarne", installer)
        self.assertIn('lucarne_volume_path=', installer)
        self.assertIn('--exclude "$lucarne_volume_path/downloads"', installer)
        self.assertLess(installer.index(backup), installer.index(first_host_change))

    def test_purge_removes_only_explicitly_managed_service_data(self) -> None:
        config = example()
        for name in ("vaultwarden", "uptime_kuma", "mcp", "appapi", "lucarne"):
            config["services"][name]["enabled"] = False
            config["services"][name]["purge"] = True
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            installer = (destination / "scripts/install.sh").read_text()
            nextcloud_setup = (
                destination / "scripts/configure-nextcloud.sh"
            ).read_text()

        self.assertIn("disable_compose_project vaultwarden", installer)
        self.assertIn("the Vaultwarden data", installer)
        self.assertIn("the Uptime Kuma data", installer)
        self.assertIn("the MCP configuration", installer)
        self.assertIn("docker rm --force appapi-harp", installer)
        self.assertIn("the AppAPI/HaRP certificates", installer)
        self.assertIn("app_api:app:unregister --rm-data lucarne", nextcloud_setup)
        self.assertIn("app_api:daemon:unregister harp_citadelle", nextcloud_setup)
        self.assertNotIn("rm -rf -- /", installer)
        preliminary_verification = '"$BUNDLE_DIR/scripts/verify.sh" pre-purge'
        final_verification = '"$BUNDLE_DIR/scripts/verify.sh" final'
        preliminary_index = installer.index(preliminary_verification)
        first_purge_index = installer.index("purge_managed_directory", preliminary_index)
        self.assertIn(final_verification, installer)
        self.assertLess(preliminary_index, first_purge_index)
        self.assertLess(first_purge_index, installer.index(final_verification))
        self.assertLess(
            installer.index('"$BUNDLE_DIR/scripts/configure-nextcloud.sh" configure'),
            preliminary_index,
        )
        self.assertLess(
            preliminary_index,
            installer.index('"$BUNDLE_DIR/scripts/configure-nextcloud.sh" remove'),
        )

    def test_disabling_lucarne_unregisters_it_without_deleting_data(self) -> None:
        config = validate_config(example())
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            nextcloud_setup = (
                destination / "scripts/configure-nextcloud.sh"
            ).read_text()

        self.assertIn("app_api:app:unregister lucarne", nextcloud_setup)
        self.assertNotIn("app_api:app:unregister --rm-data lucarne", nextcloud_setup)

    def test_service_ip_must_be_wireguard_server(self) -> None:
        config = example()
        config["services"]["nextcloud"]["endpoint"] = "http://192.168.1.10:8080"
        with self.assertRaisesRegex(CitadelleError, "WireGuard address"):
            validate_config(config)

    def test_client_dns_must_be_wireguard_server(self) -> None:
        config = example()
        config["network"]["wireguard"]["client_dns"] = "10.8.0.53"
        with self.assertRaisesRegex(CitadelleError, "client_dns"):
            validate_config(config)

    def test_lucarne_is_installed_from_app_store(self) -> None:
        config = example()
        config["installation"]["service_uid"] = 1001
        config["services"]["appapi"]["enabled"] = True
        config["services"]["lucarne"]["enabled"] = True
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            script = (destination / "scripts/configure-nextcloud.sh").read_text()

        self.assertIn(
            "occ_lucarne_deploy app_api:app:register lucarne harp_citadelle --wait-finish",
            script,
        )
        self.assertIn("occ_lucarne_deploy app_api:app:update lucarne --wait-finish", script)
        self.assertNotIn("app:update lucarne --enabled", script)
        self.assertIn(
            f"LUCARNE_MINIMUM_VERSION={VERSIONS['lucarne']['minimum_version']}", script
        )
        self.assertIn("service_docker start nc_app_lucarne", script)
        self.assertNotIn("raw.githubusercontent.com/RomainDel59/lucarne", script)
        self.assertIn('"needsDbUpgrade":false', script)
        self.assertIn("timeout 1200", script)
        self.assertIn('if [ "$lucarne_status" -eq 124 ]; then', script)
        self.assertIn("Lucarne is not ready after 20 minutes", script)
        self.assertNotIn("citadelle-caddy-root.crt", script)

    def test_internal_tls_ca_is_trusted_by_nextcloud(self) -> None:
        config = example()
        config["access"]["tls"] = {"mode": "internal"}
        for service in config["services"].values():
            if service.get("endpoint"):
                service["endpoint"] = service["endpoint"].replace(
                    "http://", "https://"
                )
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            compose = (destination / "services/nextcloud/compose.yml").read_text()
            installer = (destination / "scripts/install.sh").read_text()
            configurer = (destination / "scripts/configure-nextcloud.sh").read_text()
            verifier = (destination / "scripts/verify.sh").read_text()

        self.assertIn(
            "occ security:certificates:import /tmp/citadelle-caddy-root.crt", configurer
        )
        self.assertIn("/nextcloud/caddy-ca/caddy-root.crt", configurer)
        self.assertIn("grep -Fq citadelle-caddy-root.crt", verifier)
        self.assertIn(
            "/nextcloud/caddy-ca/ca-certificates.crt:/etc/ssl/certs/ca-certificates.crt:ro",
            compose,
        )
        self.assertNotIn("docker-entrypoint-hooks.d", compose)
        self.assertIn("/etc/ssl/certs/ca-certificates.crt", installer)
        self.assertIn(
            "/data/caddy/pki/authorities/local/root.crt", installer
        )
        self.assertIn("as_service /usr/bin/docker cp", installer)
        self.assertLess(
            installer.index("root.crt"),
            installer.index('"$BUNDLE_DIR/scripts/configure-nextcloud.sh" configure'),
        )

    def test_mcp_uses_the_configured_official_image(self) -> None:
        config = example()
        config["services"]["mcp"].update(
            {"enabled": True, "endpoint": "http://10.8.0.1:8083"}
        )
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            compose = (
                destination / "services/nextcloud-mcp-server/compose.yml"
            ).read_text()

        self.assertIn(
            f"image: {VERSIONS['images']['nextcloud_mcp_server']}", compose
        )

    def test_verifier_checks_the_complete_runtime_state(self) -> None:
        config = validate_config(example())
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            verifier = (destination / "scripts/verify.sh").read_text()

        self.assertIn("docker compose config --services", verifier)
        self.assertIn("docker compose ps --status running --services", verifier)
        self.assertIn('[ \\"\\$expected\\" = \\"\\$running\\" ]', verifier)
        self.assertIn('systemctl is-active --quiet "wg-quick@', verifier)
        self.assertIn("nft list table inet citadelle", verifier)
        self.assertIn("occ status --output=json", verifier)
        self.assertIn("Nextcloud Mail is not enabled", verifier)
        self.assertIn(
            "the service nextcloud does not respond correctly after 10 minutes", verifier
        )
        self.assertIn("citadelle-maintenance.timer", verifier)
        self.assertNotIn("\\\n\n", verifier)

    def test_verifier_checks_enabled_optional_services(self) -> None:
        config = example()
        config["installation"]["service_uid"] = 1001
        config["network"]["ddns"].update(
            {
                "enabled": True,
                "provider": "infomaniak",
                "hostname": "vpn.example.test",
            }
        )
        config["network"]["wireguard"]["public_endpoint"] = (
            "vpn.example.test:51820"
        )
        config["services"]["appapi"]["enabled"] = True
        config["services"]["lucarne"]["enabled"] = True
        config["services"]["mcp"].update(
            {"enabled": True, "endpoint": "http://10.8.0.1:8083"}
        )
        config["backup"]["enabled"] = True
        config = validate_config(config)
        secrets = empty_secrets(config)
        secrets["secrets"]["ddns"].update(
            {"username": "test", "password": "test-password"}
        )
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            verifier = (destination / "scripts/verify.sh").read_text()

        self.assertIn("check_compose nextcloud-mcp-server", verifier)
        self.assertIn("the AppAPI daemon HaRP Citadelle is not registered", verifier)
        self.assertIn("Lucarne is not installed", verifier)
        self.assertIn("dpkg --compare-versions", verifier)
        self.assertIn("check_healthy_container nc_app_lucarne", verifier)
        self.assertIn(
            "the container $container is not running and healthy after 10 minutes",
            verifier,
        )
        self.assertIn("citadelle-ddns.timer", verifier)
        self.assertIn("restic snapshots", verifier)

    def test_ddns_service_is_generated_without_secrets_in_command_line(self) -> None:
        config = example()
        config["network"]["ddns"].update(
            {
                "enabled": True,
                "provider": "infomaniak",
                "hostname": "vpn.example.test",
                "service_user": "svc-citadelle-ddns",
                "interval_minutes": 5,
            }
        )
        config["network"]["wireguard"]["public_endpoint"] = "vpn.example.test:51820"
        config = validate_config(config)
        secrets = empty_secrets(config)
        username = 'example-user"quoted'
        password = "example password\\with-specials"
        secrets["secrets"]["ddns"].update({"username": username, "password": password})
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            manifest = generate_bundle(config, secrets, destination)
            environment = (destination / "host/ddns.env").read_text()
            service = (destination / "host/citadelle-ddns.service").read_text()
            updater = (destination / "host/citadelle-ddns-update").read_text()
            timer = (destination / "host/citadelle-ddns.timer").read_text()
            installer = (destination / "scripts/install.sh").read_text()

        self.assertIn("host/citadelle-ddns.service", manifest["files"])
        self.assertIn('DDNS_HOST="vpn.example.test"', environment)
        self.assertIn('DDNS_USERNAME="example-user\\"quoted"', environment)
        self.assertIn('DDNS_PASSWORD="example password\\\\with-specials"', environment)
        self.assertIn("User=svc-citadelle-ddns", service)
        self.assertIn(
            'install -m 0755 "$BUNDLE_DIR/host/citadelle-ddns-update"',
            installer,
        )
        self.assertNotIn(username, service + updater)
        self.assertNotIn(password, service + updater)
        self.assertIn("curl --config -", updater)
        self.assertIn("OnUnitActiveSec=5min", timer)

    def test_ddns_secrets_are_required_when_enabled(self) -> None:
        config = example()
        config["network"]["ddns"].update(
            {"enabled": True, "provider": "infomaniak", "hostname": "vpn.example.test"}
        )
        config["network"]["wireguard"]["public_endpoint"] = "vpn.example.test:51820"
        config = validate_config(config)
        missing = missing_secret_paths(config, empty_secrets(config))
        self.assertIn("ddns.username", missing)
        self.assertIn("ddns.password", missing)

    def test_unsupported_ddns_provider_is_rejected(self) -> None:
        config = example()
        config["network"]["ddns"].update(
            {"enabled": True, "provider": "unsupported", "hostname": "vpn.example.test"}
        )
        with self.assertRaisesRegex(CitadelleError, "Unsupported DDNS provider"):
            validate_config(config)

    def test_wireguard_is_mandatory_and_generates_client_configuration(self) -> None:
        config = validate_config(example())
        secrets = empty_secrets(config)
        generated = generate_internal_secrets(secrets, config)
        self.assertIn("wireguard.server_private_key", generated)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            manifest = generate_bundle(config, secrets, destination)
            server = (destination / "host/wireguard.conf").read_text()
            client = (
                destination / "clients/wireguard/main-workstation.conf.example"
            ).read_text()
            installer = (destination / "scripts/install.sh").read_text()

        self.assertIn("host/wireguard.conf", manifest["files"])
        self.assertIn("clients/wireguard/main-workstation.conf.example", manifest["files"])
        self.assertIn("Address = 10.8.0.1/24", server)
        self.assertIn("AllowedIPs = 10.8.0.1/32", client)
        self.assertIn("Endpoint = 192.168.1.10:51820", client)
        self.assertIn("PrivateKey = <CLIENT_PRIVATE_KEY>", client)
        self.assertNotIn("client_private_key", json.dumps(secrets))
        comparison = "current_public_key"
        installation = 'install -m 0600 "$BUNDLED_WIREGUARD_CONFIG"'
        self.assertLess(installer.index(comparison), installer.index(installation))

    def test_wireguard_peer_must_use_the_vpn_network(self) -> None:
        config = example()
        config["network"]["wireguard"]["peers"][0]["address"] = "10.9.0.2/32"
        with self.assertRaisesRegex(CitadelleError, "/32 address of the network"):
            validate_config(config)

    def test_only_vpn_access_scope_is_accepted(self) -> None:
        config = example()
        config["access"]["scope"] = "public"
        with self.assertRaisesRegex(CitadelleError, "access.scope"):
            validate_config(config)

    def test_invalid_ssh_public_key_is_rejected(self) -> None:
        config = example()
        config["installation"]["ssh"]["authorized_keys"] = ["not-a-public-key"]
        with self.assertRaisesRegex(CitadelleError, "SSH public key #1"):
            validate_config(config)

    def test_ssh_keys_are_added_without_replacing_existing_keys(self) -> None:
        config = example()
        config["installation"]["ssh"]["authorized_keys"] = [
            "ssh-ed25519 ZHVtbXk= poste-test"
        ]
        config = validate_config(config)
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            script = (destination / "scripts/install.sh").read_text()

        self.assertIn("grep -Fqx --", script)
        self.assertIn('>> "$AUTHORIZED_KEYS_FILE"', script)
        self.assertIn("PasswordAuthentication no", script)
        self.assertIn("KbdInteractiveAuthentication no", script)
        self.assertLess(script.index("sshd -t"), script.index("systemctl reload ssh"))
        self.assertIn("the previous configuration was restored", script)

    def test_restic_secret_is_validated_before_installing_it(self) -> None:
        config = example()
        config["backup"]["enabled"] = True
        config = validate_config(config)
        secrets = empty_secrets(config)
        secrets["secrets"]["wireguard"]["server_private_key"] = generate_private_key()
        generate_internal_secrets(secrets, config)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            generate_bundle(config, secrets, destination)
            script = (destination / "scripts/install.sh").read_text()

        validation = 'RESTIC_PASSWORD_FILE="$BUNDLED_RESTIC_PASSWORD_FILE" \\\n\trestic snapshots'
        installation = (
            'install -m 0600 "$BUNDLED_RESTIC_PASSWORD_FILE" '
            "/etc/citadelle/restic-password"
        )
        self.assertLess(script.index(validation), script.index(installation))
        self.assertNotIn(
            "RESTIC_PASSWORD_FILE=/etc/citadelle/restic-password restic snapshots", script
        )


if __name__ == "__main__":
    unittest.main()
