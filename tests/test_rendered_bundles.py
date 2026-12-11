"""Checks the generated files themselves, with the tools that will run them.

The other tests check what the templates contain; these ones render complete
bundles for representative configurations and check that every shell script is
valid for sh and ShellCheck, and that every Compose file is valid for Docker
Compose. The tools are optional locally, where a missing one skips its check,
but the CI sets CITADELLE_REQUIRE_TOOLS so that a missing tool fails instead.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from citadelle.configuration import validate_config
from citadelle.generator import generate_bundle
from citadelle.secrets import empty_secrets, generate_internal_secrets

ROOT = Path(__file__).resolve().parents[1]
REQUIRE_TOOLS = os.environ.get("CITADELLE_REQUIRE_TOOLS") == "1"
SHELLCHECK_OPTIONS = [
    "--shell=sh",
    "--severity=style",
    # The scripts define their variables for every configuration, but each one only uses
    # those its own services need.
    "--exclude=SC2034",
    # Configuration values, such as an account named "admin", may look like command names.
    "--exclude=SC2209",
    # Secrets and hashes are written between single quotes precisely so that their "$"
    # stay literal.
    "--exclude=SC2016",
    # "check && check || fail" is the idiom of the scripts: fail must run if either fails.
    "--exclude=SC2015",
    # /etc/os-release only exists on the server.
    "--exclude=SC1091",
]
# Values that break a script or a file when they are not quoted properly.
TRICKY = "pa ss'$&;word # \"x\" ${HOME}"


def example() -> dict[str, Any]:
    return yaml.safe_load((ROOT / "citadelle.example.yml").read_text(encoding="utf-8"))


def minimal(config: dict[str, Any], secrets: Callable[[dict[str, Any]], None]) -> None:
    config["installation"]["ssh"] = {
        "enabled": False,
        "password_authentication": False,
        "authorized_keys": [],
    }
    config["services"]["vaultwarden"].update({"enabled": False, "endpoint": None})


def internal_tls(config: dict[str, Any], secrets: Callable[[dict[str, Any]], None]) -> None:
    config["access"]["tls"] = {"mode": "internal"}
    _use_https(config)


def complete(config: dict[str, Any], secrets: Callable[[dict[str, Any]], None]) -> None:
    config["installation"]["service_uid"] = 1001
    config["installation"]["required_mounts"] = ["/srv/citadelle"]
    config["network"]["ddns"].update(
        {"enabled": True, "provider": "infomaniak", "hostname": "vpn.example.test"}
    )
    config["network"]["wireguard"]["public_endpoint"] = "vpn.example.test:51820"
    config["access"]["tls"] = {"mode": "dns", "dns_provider": "infomaniak"}
    services = config["services"]
    for application in services["nextcloud"]["applications"].values():
        application["enabled"] = True
    services["nextcloud"]["disabled_applications"] = ["firstrunwizard", "recommendations"]
    services["vaultwarden"]["signups_allowed"] = False
    services["uptime_kuma"].update({"enabled": True, "endpoint": "http://10.8.0.1:8082"})
    services["mcp"].update({"enabled": True, "endpoint": "http://10.8.0.1:8083"})
    services["appapi"]["enabled"] = True
    services["lucarne"]["enabled"] = True
    _use_https(config)
    smtp = {
        "host": "smtp.example.test",
        "port": 465,
        "security": "ssl",
        "username": "jane@example.test",
    }
    config["mail"]["system"] = {
        "enabled": True,
        "sender": "nextcloud@example.test",
        "smtp": {**smtp, "port": 587, "security": "auto", "authentication": True},
    }
    config["mail"]["accounts"] = [
        {
            "id": "jane",
            "email": "jane@example.test",
            "display_name": "Jane O'Connor & Co",
            "imap": {**smtp, "host": "imap.example.test", "port": 993},
            "smtp": smtp,
        }
    ]

    def fill(root: dict[str, Any]) -> None:
        root["dns"]["api_token"] = TRICKY
        root["ddns"].update({"username": TRICKY, "password": TRICKY})
        root["nextcloud"]["admin_password"] = TRICKY
        root["mail"]["system"]["smtp_password"] = TRICKY
        root["mail"]["accounts"]["jane"] = {
            "imap_password": TRICKY,
            "smtp_password": TRICKY,
        }

    secrets(fill)


def _use_https(config: dict[str, Any]) -> None:
    for service in config["services"].values():
        if service.get("endpoint"):
            service["endpoint"] = service["endpoint"].replace("http://", "https://")


CONFIGURATIONS = {
    "example": lambda config, secrets: None,
    "minimal": minimal,
    "internal-tls": internal_tls,
    "complete": complete,
}


def render(name: str, destination: Path) -> None:
    config = example()
    fills: list[Callable[[dict[str, Any]], None]] = []
    CONFIGURATIONS[name](config, fills.append)
    config = validate_config(config)
    secrets = empty_secrets(config)
    for fill in fills:
        fill(secrets["secrets"])
    generate_internal_secrets(secrets, config)
    generate_bundle(config, secrets, destination)


def shell_scripts(bundle: Path) -> list[Path]:
    return sorted(
        path
        for path in bundle.rglob("*")
        if path.is_file() and path.read_bytes().startswith(b"#!/bin/sh")
    )


def run(command: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)


def available(tool: str, *check: str) -> bool:
    found = shutil.which(tool) is not None and (not check or run([tool, *check]).returncode == 0)
    if not found and REQUIRE_TOOLS:
        raise AssertionError(f"{tool} is required by CITADELLE_REQUIRE_TOOLS but is missing")
    return found


class RenderedBundleTests(unittest.TestCase):
    bundles: dict[str, Path]

    @classmethod
    def setUpClass(cls) -> None:
        cls._temporary = tempfile.TemporaryDirectory()
        cls.bundles = {}
        for name in CONFIGURATIONS:
            destination = Path(cls._temporary.name) / name
            render(name, destination)
            cls.bundles[name] = destination

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temporary.cleanup()

    def test_every_configuration_has_shell_scripts(self) -> None:
        for name, bundle in self.bundles.items():
            with self.subTest(configuration=name):
                scripts = {path.name for path in shell_scripts(bundle)}
                self.assertIn("install.sh", scripts)
                self.assertIn("verify.sh", scripts)

    def test_shell_scripts_have_valid_syntax(self) -> None:
        shell = shutil.which("dash") or shutil.which("sh")
        if shell is None or os.name == "nt":
            if REQUIRE_TOOLS:
                self.fail("a POSIX sh is required by CITADELLE_REQUIRE_TOOLS")
            self.skipTest("no POSIX sh available")
        for name, bundle in self.bundles.items():
            for script in shell_scripts(bundle):
                with self.subTest(configuration=name, script=script.name):
                    result = run([shell, "-n", str(script)])
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_shell_scripts_pass_shellcheck(self) -> None:
        if not available("shellcheck", "--version"):
            self.skipTest("shellcheck is not installed")
        for name, bundle in self.bundles.items():
            for script in shell_scripts(bundle):
                with self.subTest(configuration=name, script=script.name):
                    result = run(["shellcheck", *SHELLCHECK_OPTIONS, str(script)])
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_compose_files_are_valid(self) -> None:
        if not available("docker", "compose", "version"):
            self.skipTest("Docker Compose is not installed")
        for name, bundle in self.bundles.items():
            for compose_file in sorted(bundle.rglob("compose.yml")):
                project = compose_file.parent
                with self.subTest(configuration=name, project=project.name):
                    result = run(["docker", "compose", "config", "--quiet"], cwd=project)
                    self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
