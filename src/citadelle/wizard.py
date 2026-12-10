from __future__ import annotations

import getpass
from pathlib import Path
from typing import Any

from .configuration import validate_config
from .ddns import provider_definition, provider_names
from .errors import CitadelleError
from .io import dump_yaml
from .secrets import empty_secrets, generate_internal_secrets


def _text(label: str, default: str | None = None, required: bool = True) -> str:
    suffix = f" [{default}]" if default is not None else ""
    while True:
        value = input(f"{label}{suffix}: ").strip()
        if value:
            return value
        if default is not None:
            return default
        if not required:
            return ""
        print("A value is required.")


def _choice(label: str, choices: list[str], default: str) -> str:
    while True:
        value = _text(f"{label} ({'/'.join(choices)})", default)
        if value in choices:
            return value
        print("Invalid choice.")


def _boolean(label: str, default: bool) -> bool:
    default_text = "y" if default else "n"
    while True:
        value = _text(f"{label} (y/n)", default_text).lower()
        if value in {"o", "oui", "y", "yes"}:
            return True
        if value in {"n", "non", "no"}:
            return False
        print("Answer yes or no.")


def _integer(label: str, default: int) -> int:
    while True:
        value = _text(label, str(default))
        try:
            return int(value)
        except ValueError:
            print("Enter an integer.")


def _secret(label: str, required: bool = False) -> str:
    while True:
        value = getpass.getpass(f"{label} (empty = generate automatically): ")
        if value or not required:
            return value
        print("This secret comes from an external service and must be provided.")


def _endpoint_service(name: str, default_url: str, default_enabled: bool) -> dict[str, Any]:
    enabled = _boolean(f"Enable {name}", default_enabled)
    return {
        "enabled": enabled,
        "endpoint": _text(f"{name} URL", default_url) if enabled else None,
    }


def configure(config_path: Path, secrets_path: Path, force: bool = False) -> list[str]:
    if not force and (config_path.exists() or secrets_path.exists()):
        raise CitadelleError(
            "The configuration already exists. Use --force only to replace it."
        )

    print("Configuring a new Citadelle on Debian 13")
    instance_name = _text("Instance name", "citadelle")
    operator_user = _text("Debian administrator account", "admin")
    service_user = _text("Rootless Docker service account", "svc-citadelle")
    service_uid = _integer("Service account UID", 1001)
    install_directory = _text("Installation directory", "/opt/citadelle")
    data_directory = _text("Data directory", "/srv/citadelle")
    required_mounts = _text(
        "Required mount points, separated by spaces",
        "",
        required=False,
    ).split()
    proxy_subnet = _text("Shared Docker subnet", "172.30.0.0/16")
    ssh_enabled = _boolean("Configure and harden the SSH server", True)
    ssh_password_authentication = False
    ssh_authorized_keys: list[str] = []
    if ssh_enabled:
        ssh_password_authentication = _boolean(
            "Allow SSH password authentication", False
        )
        print(
            "Add the public key of each computer allowed to connect. "
            "Leave empty to finish."
        )
        while public_key := _text("SSH public key", required=False):
            ssh_authorized_keys.append(public_key)
    automatic_updates_enabled = _boolean("Enable automatic Debian updates", True)
    automatic_updates_time = _text("Daily maintenance time", "02:00")
    automatic_reboot = automatic_updates_enabled and _boolean(
        "Allow an automatic reboot after updates", False
    )
    docker_dns = _text("Docker DNS servers, separated by spaces", "1.1.1.1 9.9.9.9").split()
    docker_log_max_size = _text("Maximum size of a Docker log", "10m")
    docker_log_max_file = _integer("Number of Docker logs kept", 3)

    ddns_enabled = _boolean("Enable dynamic DNS", False)
    ddns_provider = (
        _choice("DDNS provider", provider_names(), "infomaniak") if ddns_enabled else None
    )
    ddns_hostname = _text("Public dynamic DNS name") if ddns_enabled else None
    ddns_service_user = _text("Dynamic DNS system account", "svc-citadelle-ddns")
    ddns_interval = _integer("DDNS update interval in minutes", 5)

    wireguard_interface = _text("WireGuard interface", "wg0")
    wireguard_address = _text("Server address in the VPN", "10.8.0.1/24")
    wireguard_port = _integer("WireGuard UDP port", 51820)
    wireguard_endpoint = _text(
        "Public or local WireGuard endpoint",
        f"{ddns_hostname}:{wireguard_port}" if ddns_hostname else f"192.168.1.10:{wireguard_port}",
    )
    wireguard_client_dns = _text("DNS server provided to VPN clients", "10.8.0.1")
    wireguard_peers: list[dict[str, Any]] = []
    print(
        "Each device must first generate its own WireGuard key pair. "
        "Keep its private key on that device only and enter only its "
        "public key here."
    )
    while not wireguard_peers or _boolean("Add another WireGuard device", False):
        peer_number = len(wireguard_peers) + 2
        wireguard_peers.append(
            {
                "id": _text("Device identifier"),
                "public_key": _text("Device WireGuard public key"),
                "address": _text("Device VPN address", f"10.8.0.{peer_number}/32"),
            }
        )

    scope = "vpn"
    tls_mode = _choice("TLS mode", ["off", "automatic", "internal", "dns"], "off")
    tls: dict[str, Any] = {"mode": tls_mode}
    if tls_mode == "dns":
        tls["dns_provider"] = "infomaniak"
    trusted_proxies_text = _text(
        "Reverse proxy subnets, separated by spaces",
        proxy_subnet,
        required=False,
    )

    wireguard_server_ip = wireguard_address.split("/", maxsplit=1)[0]
    nextcloud = _endpoint_service(
        "Nextcloud", f"http://{wireguard_server_ip}:8080", True
    )
    nextcloud["admin_user"] = _text("Nextcloud administrator", operator_user)
    nextcloud["applications"] = {
        "bookmarks": {"enabled": _boolean("Install Nextcloud Bookmarks", False)},
        "calendar": {"enabled": _boolean("Install Nextcloud Calendar", False)},
        "contacts": {"enabled": _boolean("Install Nextcloud Contacts", False)},
        "photos": {"enabled": _boolean("Enable Nextcloud Photos", False)},
    }
    nextcloud["disabled_applications"] = _text(
        "Nextcloud applications to keep disabled, separated by spaces",
        required=False,
    ).split()
    vaultwarden = _endpoint_service(
        "Vaultwarden", f"http://{wireguard_server_ip}:8081", True
    )
    vaultwarden["purge"] = False
    vaultwarden["signups_allowed"] = _boolean(
        "Allow Vaultwarden signups", True
    )
    uptime = _endpoint_service(
        "Uptime Kuma", f"http://{wireguard_server_ip}:8082", False
    )
    uptime["purge"] = False
    mcp = _endpoint_service(
        "Nextcloud MCP Server", f"http://{wireguard_server_ip}:8083", False
    )
    mcp["purge"] = False
    mcp["nextcloud_username"] = nextcloud["admin_user"]
    appapi_enabled = _boolean("Enable AppAPI/HaRP", False)
    lucarne_enabled = appapi_enabled and _boolean("Install Lucarne", False)

    backup_enabled = True
    backup_repository = _text("Restic repository", "/mnt/backup/restic")

    system_mail_enabled = _boolean("Configure Nextcloud system mail", False)
    system_mail: dict[str, Any] = {"enabled": system_mail_enabled}
    if system_mail_enabled:
        system_mail_sender = _text("System mail sender address")
        system_smtp_host = _text("System mail SMTP server")
        system_smtp_security = _choice(
            "System mail SMTP security", ["auto", "ssl"], "auto"
        )
        system_smtp_port = _integer(
            "System mail SMTP port",
            465 if system_smtp_security == "ssl" else 587,
        )
        system_smtp_authentication = _boolean("SMTP authentication required", True)
        system_mail = {
            "enabled": True,
            "sender": system_mail_sender,
            "smtp": {
                "host": system_smtp_host,
                "port": system_smtp_port,
                "security": system_smtp_security,
                "authentication": system_smtp_authentication,
                "username": (
                    _text("System mail SMTP user", system_mail_sender)
                    if system_smtp_authentication
                    else None
                ),
            },
        }
    else:
        system_mail.update({"sender": None, "smtp": None})

    mail_accounts: list[dict[str, Any]] = []
    while _boolean("Add an IMAP/SMTP account", False):
        identifier = _text("Short account identifier")
        email = _text("Email address")
        display_name = _text("Display name", email)
        imap_host = _text("IMAP server")
        imap_security = _choice("IMAP security", ["none", "starttls", "ssl"], "ssl")
        imap_port = _integer("IMAP port", 993 if imap_security == "ssl" else 143)
        imap_user = _text("IMAP user", email)
        smtp_host = _text("SMTP server")
        smtp_security = _choice("SMTP security", ["none", "starttls", "ssl"], "starttls")
        smtp_port = _integer("SMTP port", 465 if smtp_security == "ssl" else 587)
        smtp_user = _text("SMTP user", email)
        mail_accounts.append(
            {
                "id": identifier,
                "email": email,
                "display_name": display_name,
                "imap": {
                    "host": imap_host,
                    "port": imap_port,
                    "security": imap_security,
                    "username": imap_user,
                },
                "smtp": {
                    "host": smtp_host,
                    "port": smtp_port,
                    "security": smtp_security,
                    "username": smtp_user,
                },
            }
        )

    config: dict[str, Any] = {
        "version": 1,
        "instance": {"name": instance_name, "deployment": "new"},
        "installation": {
            "operator_user": operator_user,
            "service_user": service_user,
            "service_uid": service_uid,
            "directory": install_directory,
            "data_directory": data_directory,
            "required_mounts": required_mounts,
            "proxy_subnet": proxy_subnet,
            "docker_rootless": True,
            "ssh": {
                "enabled": ssh_enabled,
                "password_authentication": ssh_password_authentication,
                "authorized_keys": ssh_authorized_keys,
            },
            "automatic_updates": {
                "enabled": automatic_updates_enabled,
                "time": automatic_updates_time,
                "automatic_reboot": automatic_reboot,
            },
            "docker": {
                "dns": docker_dns,
                "logging": {
                    "driver": "json-file",
                    "max_size": docker_log_max_size,
                    "max_file": docker_log_max_file,
                },
            },
        },
        "network": {
            "ddns": {
                "enabled": ddns_enabled,
                "provider": ddns_provider,
                "hostname": ddns_hostname,
                "service_user": ddns_service_user,
                "interval_minutes": ddns_interval,
            },
            "wireguard": {
                "interface": wireguard_interface,
                "address": wireguard_address,
                "listen_port": wireguard_port,
                "public_endpoint": wireguard_endpoint,
                "client_dns": wireguard_client_dns,
                "peers": wireguard_peers,
            },
        },
        "access": {
            "scope": scope,
            "trusted_proxies": trusted_proxies_text.split(),
            "tls": tls,
        },
        "services": {
            "nextcloud": nextcloud,
            "vaultwarden": vaultwarden,
            "uptime_kuma": uptime,
            "mcp": mcp,
            "appapi": {"enabled": appapi_enabled, "purge": False},
            "lucarne": {"enabled": lucarne_enabled, "purge": False},
        },
        "backup": {
            "enabled": backup_enabled,
            "repository": backup_repository,
            "retention": {"daily": 7, "weekly": 4, "monthly": 12, "yearly": 100},
        },
        "mail": {"system": system_mail, "accounts": mail_accounts},
    }
    config = validate_config(config)
    secret_data = empty_secrets(config)
    root = secret_data["secrets"]
    if ddns_enabled:
        provider = provider_definition(ddns_provider)
        assert provider is not None
        for name, credential in provider["credentials"].items():
            root["ddns"][name] = _secret(credential["label"], required=True)
    if tls_mode == "dns":
        root["dns"]["api_token"] = _secret("DNS API token", required=True)
    root["nextcloud"]["database_root_password"] = _secret("MariaDB root password")
    root["nextcloud"]["database_password"] = _secret("Nextcloud MariaDB password")
    root["nextcloud"]["admin_password"] = _secret("Nextcloud administrator password")
    if appapi_enabled:
        root["nextcloud"]["appapi_shared_key"] = _secret("AppAPI/HaRP shared key")
    if vaultwarden["enabled"]:
        root["vaultwarden"]["admin_access_token"] = _secret(
            "Vaultwarden administrator access token"
        )
    if backup_enabled:
        root["backup"]["restic_password"] = _secret("Restic password")
    if system_mail_enabled and system_mail["smtp"]["authentication"]:
        root["mail"]["system"]["smtp_password"] = _secret(
            "System mail SMTP password", required=True
        )
    for account in mail_accounts:
        account_secrets = root["mail"]["accounts"][account["id"]]
        account_secrets["imap_password"] = _secret(
            f"IMAP password ({account['email']})", required=True
        )
        account_secrets["smtp_password"] = _secret(
            f"SMTP password ({account['email']})", required=True
        )

    generated = generate_internal_secrets(secret_data, config)
    dump_yaml(config_path, config, mode=0o600)
    dump_yaml(secrets_path, secret_data, mode=0o600)
    return generated
