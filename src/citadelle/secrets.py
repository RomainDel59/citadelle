from __future__ import annotations

import binascii
import secrets as secure_random
from pathlib import Path
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from .ddns import provider_definition
from .errors import CitadelleError
from .io import dump_yaml, load_yaml
from .wireguard import generate_private_key, public_key

VAULTWARDEN_PASSWORD_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65540,
    parallelism=4,
    hash_len=32,
    salt_len=16,
)


def empty_secrets(config: dict[str, Any]) -> dict[str, Any]:
    ddns_provider = provider_definition(config.get("network", {}).get("ddns", {}).get("provider"))
    ddns_credentials = (
        {name: "" for name in ddns_provider["credentials"]} if ddns_provider else {}
    )
    mail_accounts = {
        account["id"]: {"imap_password": "", "smtp_password": ""}
        for account in config.get("mail", {}).get("accounts", [])
    }
    return {
        "version": 1,
        "secrets": {
            "dns": {"api_token": ""},
            "ddns": ddns_credentials,
            "wireguard": {"server_private_key": ""},
            "nextcloud": {
                "database_root_password": "",
                "database_password": "",
                "admin_password": "",
                "appapi_shared_key": "",
            },
            "vaultwarden": {"admin_access_token": "", "admin_token_hash": ""},
            "mcp": {"nextcloud_app_password": ""},
            "backup": {"restic_password": ""},
            "mail": {"system": {"smtp_password": ""}, "accounts": mail_accounts},
        },
    }


def generate_internal_secrets(data: dict[str, Any], config: dict[str, Any]) -> list[str]:
    generated: list[str] = []
    internal = {
        ("nextcloud", "database_root_password"): 32,
        ("nextcloud", "database_password"): 32,
        ("nextcloud", "admin_password"): 24,
        ("nextcloud", "appapi_shared_key"): 32,
        ("backup", "restic_password"): 48,
    }
    root = data["secrets"]
    for (section, key), byte_count in internal.items():
        if not root[section].get(key):
            root[section][key] = secure_random.token_urlsafe(byte_count)
            generated.append(f"{section}.{key}")
    if config["services"]["vaultwarden"]["enabled"]:
        vaultwarden = root["vaultwarden"]
        access_token = vaultwarden.get("admin_access_token")
        token_hash = vaultwarden.get("admin_token_hash")
        if not access_token and not token_hash:
            access_token = secure_random.token_urlsafe(48)
            vaultwarden["admin_access_token"] = access_token
            generated.append("vaultwarden.admin_access_token")
        if access_token and not token_hash:
            vaultwarden["admin_token_hash"] = VAULTWARDEN_PASSWORD_HASHER.hash(access_token)
            generated.append("vaultwarden.admin_token_hash")
    if (
        config["instance"]["deployment"] == "new"
        and not root["wireguard"].get("server_private_key")
    ):
        root["wireguard"]["server_private_key"] = generate_private_key()
        generated.append("wireguard.server_private_key")
    return generated


def parse_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def import_env_secrets(
    config: dict[str, Any], services_dir: Path, destination: Path
) -> tuple[list[str], list[str]]:
    data = load_yaml(destination) if destination.exists() else empty_secrets(config)
    root = data["secrets"]
    mappings = {
        services_dir / "caddy" / "caddy.env": [
            ("INFOMANIAK_API_TOKEN", root["dns"], "api_token", "dns.api_token")
        ],
        services_dir / "nextcloud" / "nextcloud-db.env": [
            (
                "MYSQL_ROOT_PASSWORD",
                root["nextcloud"],
                "database_root_password",
                "nextcloud.database_root_password",
            ),
            (
                "MYSQL_PASSWORD",
                root["nextcloud"],
                "database_password",
                "nextcloud.database_password",
            ),
        ],
        services_dir / "nextcloud" / "nextcloud.env": [
            (
                "NEXTCLOUD_ADMIN_PASSWORD",
                root["nextcloud"],
                "admin_password",
                "nextcloud.admin_password",
            ),
        ],
        services_dir / "nextcloud" / "appapi-harp.env": [
            (
                "HP_SHARED_KEY",
                root["nextcloud"],
                "appapi_shared_key",
                "nextcloud.appapi_shared_key",
            ),
        ],
        services_dir / "nextcloud-mcp-server" / "nextcloud-mcp-server.env": [
            (
                "NEXTCLOUD_PASSWORD",
                root["mcp"],
                "nextcloud_app_password",
                "mcp.nextcloud_app_password",
            ),
        ],
    }
    imported: list[str] = []
    for env_path, entries in mappings.items():
        env = parse_env(env_path)
        for env_key, target, target_key, label in entries:
            if env.get(env_key):
                target[target_key] = env[env_key]
                imported.append(label)

    vaultwarden_env = parse_env(services_dir / "vaultwarden" / "vaultwarden.env")
    legacy_admin_token = vaultwarden_env.get("ADMIN_TOKEN")
    if legacy_admin_token:
        target_key = (
            "admin_token_hash" if legacy_admin_token.startswith("$argon2") else "admin_access_token"
        )
        root["vaultwarden"][target_key] = legacy_admin_token
        imported.append(f"vaultwarden.{target_key}")
        generate_internal_secrets(data, config)

    missing = missing_secret_paths(config, data)
    dump_yaml(destination, data, mode=0o600)
    return imported, missing


def missing_secret_paths(config: dict[str, Any], data: dict[str, Any]) -> list[str]:
    root = data.get("secrets", {})
    required: list[tuple[str, ...]] = [
        ("nextcloud", "database_root_password"),
        ("nextcloud", "database_password"),
        ("nextcloud", "admin_password"),
    ]
    if config["access"]["tls"]["mode"] == "dns":
        required.append(("dns", "api_token"))
    if config["network"]["ddns"]["enabled"]:
        provider = provider_definition(config["network"]["ddns"]["provider"])
        if provider:
            required.extend(("ddns", credential) for credential in provider["credentials"])
    if config["instance"]["deployment"] == "adopt":
        required.append(("wireguard", "server_private_key"))
    if config["services"]["appapi"]["enabled"]:
        required.append(("nextcloud", "appapi_shared_key"))
    if config["services"]["vaultwarden"]["enabled"]:
        required.append(("vaultwarden", "admin_token_hash"))
    # A new instance creates its MCP app password with OCC after Nextcloud
    # first starts. An adoption must provide the existing token so that no
    # new access is created silently.
    if config["services"]["mcp"]["enabled"] and config["instance"]["deployment"] == "adopt":
        required.append(("mcp", "nextcloud_app_password"))
    if config["backup"]["enabled"]:
        required.append(("backup", "restic_password"))
    system_mail = config["mail"]["system"]
    if system_mail["enabled"] and system_mail["smtp"]["authentication"]:
        required.append(("mail", "system", "smtp_password"))
    for account in config.get("mail", {}).get("accounts", []):
        required.append(("mail", "accounts", account["id"], "imap_password"))
        required.append(("mail", "accounts", account["id"], "smtp_password"))

    missing: list[str] = []
    for path in required:
        value: Any = root
        for part in path:
            value = value.get(part, {}) if isinstance(value, dict) else {}
        if not value:
            missing.append(".".join(path))
    private_key = root.get("wireguard", {}).get("server_private_key")
    if private_key:
        try:
            public_key(private_key)
        except (ValueError, binascii.Error) as exc:
            raise CitadelleError("wireguard.server_private_key is invalid.") from exc
    if config["services"]["vaultwarden"]["enabled"]:
        vaultwarden = root.get("vaultwarden", {})
        access_token = vaultwarden.get("admin_access_token")
        token_hash = vaultwarden.get("admin_token_hash")
        if token_hash:
            try:
                if access_token:
                    VAULTWARDEN_PASSWORD_HASHER.verify(token_hash, access_token)
                else:
                    VAULTWARDEN_PASSWORD_HASHER.check_needs_rehash(token_hash)
            except (InvalidHashError, UnicodeError, VerificationError) as exc:
                raise CitadelleError(
                    "vaultwarden.admin_token_hash is invalid or does not match "
                    "vaultwarden.admin_access_token."
                ) from exc
    return missing


def load_secrets(path: Path) -> dict[str, Any]:
    data = load_yaml(path)
    if data.get("version") != 1 or not isinstance(data.get("secrets"), dict):
        raise CitadelleError(f"Unsupported secrets format: {path}")
    return data
