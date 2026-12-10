from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import yaml

from citadelle.configuration import validate_config
from citadelle.errors import CitadelleError
from citadelle.generator import generate_bundle
from citadelle.secrets import empty_secrets, generate_internal_secrets
from citadelle.versions import VERSIONS_PATH, image_tag_version, load_versions

ROOT = Path(__file__).resolve().parents[1]


def example() -> dict:
    return yaml.safe_load((ROOT / "citadelle.example.yml").read_text(encoding="utf-8"))


def delivered_versions() -> dict:
    return yaml.safe_load(VERSIONS_PATH.read_text(encoding="utf-8"))


class VersionsTests(unittest.TestCase):
    def load_modified(self, versions: dict) -> dict:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "versions.yml"
            path.write_text(yaml.safe_dump(versions), encoding="utf-8")
            return load_versions(path)

    def test_delivered_versions_are_valid(self) -> None:
        versions = load_versions()
        self.assertRegex(versions["nextcloud_version"], r"^[0-9]+\.[0-9]+\.[0-9]+$")
        self.assertEqual(
            versions["nextcloud_major"], int(versions["nextcloud_version"].split(".")[0])
        )

    def test_floating_image_tag_is_rejected(self) -> None:
        versions = delivered_versions()
        versions["images"]["nextcloud_mcp_server"] = (
            "ghcr.io/cbcoutinho/nextcloud-mcp-server:latest"
        )
        with self.assertRaisesRegex(CitadelleError, "forbidden floating tag"):
            self.load_modified(versions)

    def test_image_without_tag_is_rejected(self) -> None:
        versions = delivered_versions()
        versions["images"]["vaultwarden"] = "vaultwarden/server"
        with self.assertRaisesRegex(CitadelleError, "specific tag or digest"):
            self.load_modified(versions)

    def test_missing_image_is_rejected(self) -> None:
        versions = delivered_versions()
        del versions["images"]["mariadb"]
        with self.assertRaisesRegex(CitadelleError, "missing images: mariadb"):
            self.load_modified(versions)

    def test_nextcloud_tag_must_carry_its_version(self) -> None:
        versions = delivered_versions()
        versions["images"]["nextcloud"] = "nextcloud:apache"
        with self.assertRaisesRegex(CitadelleError, "images.nextcloud"):
            self.load_modified(versions)

    def test_caddy_dns_module_version_is_required(self) -> None:
        versions = delivered_versions()
        versions["caddy_dns_modules"]["infomaniak"] = "latest"
        with self.assertRaisesRegex(CitadelleError, "caddy_dns_modules.infomaniak"):
            self.load_modified(versions)

    def test_docker_package_version_must_be_exact(self) -> None:
        versions = delivered_versions()
        versions["docker_packages"]["docker-ce"] = "latest"
        with self.assertRaisesRegex(CitadelleError, "docker_packages.docker-ce"):
            self.load_modified(versions)

    def test_missing_docker_package_is_rejected(self) -> None:
        versions = delivered_versions()
        del versions["docker_packages"]["containerd.io"]
        with self.assertRaisesRegex(CitadelleError, "missing Docker packages: containerd.io"):
            self.load_modified(versions)

    def test_lucarne_minimum_version_is_required(self) -> None:
        versions = delivered_versions()
        del versions["lucarne"]["minimum_version"]
        with self.assertRaisesRegex(CitadelleError, "lucarne.minimum_version"):
            self.load_modified(versions)

    def test_image_tag_version(self) -> None:
        self.assertEqual(image_tag_version("nextcloud:35.0.1-apache"), "35.0.1")
        self.assertEqual(
            image_tag_version("nextcloud:36.0.0-apache@sha256:" + "0" * 64), "36.0.0"
        )
        self.assertIsNone(image_tag_version("nextcloud:apache"))
        self.assertIsNone(image_tag_version("registry.example:5000/nextcloud"))

    def test_bundle_uses_and_ships_delivered_versions(self) -> None:
        versions = load_versions()
        config = validate_config(example())
        secrets = empty_secrets(config)
        generate_internal_secrets(secrets, config)
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "bundle"
            manifest = generate_bundle(config, secrets, destination)
            shipped = (destination / "versions.yml").read_text(encoding="utf-8")
            installer = (destination / "scripts/install.sh").read_text(encoding="utf-8")
            recorded = json.loads((destination / "manifest.json").read_text())

        self.assertIn("versions.yml", manifest["files"])
        self.assertEqual(shipped, VERSIONS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(recorded["images"], versions["images"])
        self.assertIn(
            f"NEXTCLOUD_TARGET_VERSION={versions['nextcloud_version']}", installer
        )
        self.assertIn(f"NEXTCLOUD_TARGET_MAJOR={versions['nextcloud_major']}", installer)
        self.assertIn("can only be upgraded one major version at a time", installer)
        self.assertIn('"$BUNDLE_DIR/versions.yml" "$INSTALL_DIR/versions.yml"', installer)
        self.assertLess(
            installer.index("can only be upgraded one major version at a time"),
            installer.index("stop_project_for_backup caddy"),
        )


if __name__ == "__main__":
    unittest.main()
