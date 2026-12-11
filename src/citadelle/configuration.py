from __future__ import annotations

import base64
import binascii
import ipaddress
import posixpath
import re
from copy import deepcopy
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

import jsonschema

from .ddns import provider_definition, provider_names
from .errors import CitadelleError
from .tls import dns_provider_definition

SCHEMA_PATH = Path(__file__).with_name("schema") / "citadelle.schema.json"
# The installer passes these paths to shell commands: they are limited to characters
# that never need quoting.
SAFE_PATH_PATTERN = re.compile(r"/[A-Za-z0-9._/-]*")


def load_schema() -> dict[str, Any]:
    import json

    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    validator = jsonschema.Draft202012Validator(load_schema())
    errors = sorted(validator.iter_errors(config), key=lambda error: list(error.path))
    if errors:
        lines = []
        for error in errors:
            location = ".".join(str(part) for part in error.absolute_path) or "root"
            lines.append(f"- {location}: {error.message}")
        raise CitadelleError("Invalid configuration:\n" + "\n".join(lines))

    validated = deepcopy(config)
    for service_name in ("vaultwarden", "uptime_kuma", "mcp", "appapi", "lucarne"):
        validated["services"][service_name].setdefault("purge", False)
    _validate_networks(validated)
    _validate_paths(validated)
    _validate_docker(validated)
    _validate_ssh(validated)
    _validate_ddns(validated)
    _validate_wireguard(validated)
    _validate_services(validated)
    _validate_endpoints(validated)
    _validate_mail(validated)
    return validated


def _validate_services(config: dict[str, Any]) -> None:
    services = config["services"]
    for name in ("vaultwarden", "uptime_kuma", "mcp", "appapi", "lucarne"):
        service = services[name]
        if service["enabled"] and service["purge"]:
            raise CitadelleError(
                f"services.{name}.purge cannot be true when the service is enabled."
            )
    if services["lucarne"]["enabled"] and not services["appapi"]["enabled"]:
        raise CitadelleError("Lucarne requires services.appapi.enabled: true.")
    if services["appapi"]["purge"] and not services["lucarne"]["purge"]:
        raise CitadelleError(
            "Purging AppAPI/HaRP also requires services.lucarne.purge: true."
        )

    disabled_applications = set(services["nextcloud"]["disabled_applications"])
    protected_applications = {
        "cloud_federation_api",
        "federatedfilesharing",
        "lookup_server_connector",
    }
    forbidden = sorted(disabled_applications & protected_applications)
    if forbidden:
        raise CitadelleError(
            "Nextcloud applications always enabled that cannot be disabled: "
            + ", ".join(forbidden)
        )
    if "mail" in disabled_applications:
        raise CitadelleError(
            "Nextcloud Mail is managed by Citadelle and cannot be listed in "
            "services.nextcloud.disabled_applications."
        )
    explicitly_enabled = {
        application_id
        for application_id, application in services["nextcloud"]["applications"].items()
        if application["enabled"]
    }
    if services["appapi"]["enabled"]:
        explicitly_enabled.add("app_api")
    conflicts = sorted(disabled_applications & explicitly_enabled)
    if conflicts:
        raise CitadelleError(
            "Nextcloud applications both enabled and disabled: "
            + ", ".join(conflicts)
        )


def _validate_paths(config: dict[str, Any]) -> None:
    installation = config["installation"]
    paths = [
        ("installation.directory", installation["directory"]),
        ("installation.data_directory", installation["data_directory"]),
    ] + [
        (f"installation.required_mounts[{index}]", mount)
        for index, mount in enumerate(installation["required_mounts"])
    ]
    for label, path in paths:
        if not SAFE_PATH_PATTERN.fullmatch(path):
            raise CitadelleError(
                f"{label} may only contain letters, digits, '/', '.', '_' and '-': {path}"
            )

    install_directory = PurePosixPath(
        posixpath.normpath(config["installation"]["directory"])
    )
    data_directory = PurePosixPath(
        posixpath.normpath(config["installation"]["data_directory"])
    )
    if install_directory == PurePosixPath("/"):
        raise CitadelleError("installation.directory cannot be the root directory /.")
    if data_directory == PurePosixPath("/"):
        raise CitadelleError("installation.data_directory cannot be the root directory /.")

    repository = config["backup"]["repository"]
    if not repository:
        raise CitadelleError("backup.repository cannot be empty.")
    if repository.startswith("/"):
        repository_path = PurePosixPath(posixpath.normpath(repository))
        for protected_path, label in (
            (install_directory, "installation.directory"),
            (data_directory, "installation.data_directory"),
        ):
            if repository_path == protected_path or protected_path in repository_path.parents:
                raise CitadelleError(
                    f"backup.repository cannot be inside {label}."
                )


def _validate_networks(config: dict[str, Any]) -> None:
    import ipaddress

    try:
        proxy_subnet = ipaddress.ip_network(config["installation"]["proxy_subnet"], strict=True)
    except ValueError as exc:
        raise CitadelleError(f"installation.proxy_subnet is invalid: {exc}") from exc
    if str(proxy_subnet) not in config["access"]["trusted_proxies"]:
        raise CitadelleError("access.trusted_proxies must contain installation.proxy_subnet.")


def _validate_docker(config: dict[str, Any]) -> None:
    import ipaddress

    for server in config["installation"]["docker"]["dns"]:
        try:
            ipaddress.ip_address(server)
        except ValueError as exc:
            raise CitadelleError(f"Invalid Docker DNS server: {server}") from exc


def _validate_ssh(config: dict[str, Any]) -> None:
    ssh = config["installation"]["ssh"]
    for position, public_key in enumerate(ssh["authorized_keys"], start=1):
        if "\n" in public_key or "\r" in public_key:
            raise CitadelleError(f"Invalid SSH public key #{position}: multiple lines.")
        parts = public_key.split()
        if len(parts) < 2 or not re.fullmatch(
            r"(?:ssh-(?:ed25519|rsa)|ecdsa-sha2-nistp(?:256|384|521)|"
            r"sk-(?:ssh-ed25519|ecdsa-sha2-nistp256)@openssh\.com)",
            parts[0],
        ):
            raise CitadelleError(f"Invalid or unsupported SSH public key #{position}.")
        try:
            base64.b64decode(parts[1], validate=True)
        except (ValueError, binascii.Error) as exc:
            raise CitadelleError(f"Invalid SSH public key #{position}.") from exc


def _validate_ddns(config: dict[str, Any]) -> None:
    ddns = config["network"]["ddns"]
    if not re.fullmatch(r"[a-z_][a-z0-9_-]*", ddns["service_user"]):
        raise CitadelleError("network.ddns.service_user is not a valid system account.")
    if not ddns["enabled"]:
        return
    if provider_definition(ddns["provider"]) is None:
        supported = ", ".join(provider_names())
        raise CitadelleError(
            f"Unsupported DDNS provider: {ddns['provider']} "
            f"(available: {supported})."
        )
    hostname = ddns.get("hostname")
    if not hostname or len(hostname) > 253 or not re.fullmatch(
        r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
        r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
        hostname.lower(),
    ):
        raise CitadelleError("network.ddns.hostname must be a valid fully qualified DNS name.")


def _validate_wireguard(config: dict[str, Any]) -> None:
    wireguard = config["network"]["wireguard"]
    try:
        server_interface = ipaddress.ip_interface(wireguard["address"])
    except ValueError as exc:
        raise CitadelleError(f"network.wireguard.address is invalid: {exc}") from exc
    if server_interface.version != 4:
        raise CitadelleError("network.wireguard.address must be an IPv4 address.")

    try:
        client_dns = ipaddress.ip_address(wireguard["client_dns"])
    except ValueError as exc:
        raise CitadelleError(f"network.wireguard.client_dns is invalid: {exc}") from exc
    if client_dns != server_interface.ip:
        raise CitadelleError(
            "network.wireguard.client_dns must be the server's WireGuard address."
        )

    endpoint_match = re.fullmatch(r"(.+):([1-9][0-9]{0,4})", wireguard["public_endpoint"])
    if not endpoint_match or int(endpoint_match.group(2)) > 65535:
        raise CitadelleError("network.wireguard.public_endpoint must use the host:port format.")
    endpoint_host = endpoint_match.group(1).strip("[]").lower()
    ddns = config["network"]["ddns"]
    if ddns["enabled"] and endpoint_host != ddns["hostname"].lower():
        raise CitadelleError(
            "network.wireguard.public_endpoint must use the configured DDNS hostname."
        )

    identifiers: set[str] = set()
    addresses: set[str] = set()
    public_keys: set[str] = set()
    for peer in wireguard["peers"]:
        if peer["id"] in identifiers:
            raise CitadelleError(f"Duplicate WireGuard peer: {peer['id']}")
        identifiers.add(peer["id"])
        try:
            peer_interface = ipaddress.ip_interface(peer["address"])
        except ValueError as exc:
            raise CitadelleError(
                f"network.wireguard.peers.{peer['id']}.address is invalid: {exc}"
            ) from exc
        if (
            peer_interface.network.prefixlen != 32
            or peer_interface.ip not in server_interface.network
        ):
            raise CitadelleError(
                f"WireGuard peer {peer['id']} must use a /32 address of the network."
            )
        if peer_interface.ip == server_interface.ip:
            raise CitadelleError(
                f"WireGuard peer {peer['id']} cannot use the server address."
            )
        normalized_address = str(peer_interface)
        if normalized_address in addresses:
            raise CitadelleError(f"Duplicate WireGuard address: {normalized_address}")
        addresses.add(normalized_address)

        try:
            decoded_key = base64.b64decode(peer["public_key"], validate=True)
        except (ValueError, binascii.Error) as exc:
            raise CitadelleError(
                f"Invalid WireGuard public key for {peer['id']}."
            ) from exc
        if len(decoded_key) != 32:
            raise CitadelleError(f"Invalid WireGuard public key for {peer['id']}.")
        if peer["public_key"] in public_keys:
            raise CitadelleError(f"Duplicate WireGuard public key: {peer['id']}")
        public_keys.add(peer["public_key"])


def _validate_endpoints(config: dict[str, Any]) -> None:
    access = config["access"]
    tls_mode = access["tls"]["mode"]
    seen: dict[str, str] = {}
    wireguard_ip = ipaddress.ip_interface(config["network"]["wireguard"]["address"]).ip
    for service_name, service in config["services"].items():
        if not isinstance(service, dict) or not service.get("enabled"):
            continue
        if "endpoint" not in service:
            continue
        endpoint = service["endpoint"]
        if not endpoint:
            raise CitadelleError(
                f"services.{service_name}.endpoint is required when the service is enabled."
            )
        parsed = urlparse(endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise CitadelleError(
                f"services.{service_name}.endpoint must be a full HTTP(S) URL."
            )
        try:
            port = parsed.port
        except ValueError:
            port = 0
        if port == 0:
            raise CitadelleError(
                f"services.{service_name}.endpoint has an invalid port: "
                "it must be a number between 1 and 65535."
            )
        if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise CitadelleError(
                f"services.{service_name}.endpoint must not contain a path or a query."
            )
        try:
            endpoint_ip = ipaddress.ip_address(parsed.hostname)
        except ValueError:
            endpoint_ip = None
        if endpoint_ip is not None and endpoint_ip != wireguard_ip:
            raise CitadelleError(
                f"services.{service_name}.endpoint must use the server's WireGuard "
                "address or a DNS name."
            )
        if tls_mode == "off" and parsed.scheme != "http":
            raise CitadelleError(f"{service_name}: TLS is disabled but the URL uses HTTPS.")
        if tls_mode != "off" and parsed.scheme != "https":
            raise CitadelleError(f"{service_name}: TLS mode {tls_mode} requires an HTTPS URL.")
        key = endpoint.rstrip("/").lower()
        if key in seen:
            raise CitadelleError(
                f"Services {seen[key]} and {service_name} use the same URL."
            )
        seen[key] = service_name

    if tls_mode == "dns":
        dns_provider = access["tls"].get("dns_provider")
        if not dns_provider:
            raise CitadelleError("access.tls.dns_provider is required for TLS mode dns.")
        if dns_provider_definition(dns_provider) is None:
            raise CitadelleError(
                f"Unsupported TLS DNS provider: {dns_provider}."
            )


def _validate_mail(config: dict[str, Any]) -> None:
    system_mail = config["mail"]["system"]
    if system_mail["enabled"]:
        sender = system_mail["sender"]
        smtp = system_mail["smtp"]
        if not sender or not re.fullmatch(r"[^@\s]+@[^@\s]+", sender):
            raise CitadelleError("mail.system.sender must be a valid email address.")
        if smtp is None:
            raise CitadelleError(
                "mail.system.smtp is required when system mail is enabled."
            )
        username = smtp["username"]
        if smtp["authentication"] and not username:
            raise CitadelleError(
                "mail.system.smtp.username is required when authentication is enabled."
            )
        if not smtp["authentication"] and username is not None:
            raise CitadelleError(
                "mail.system.smtp.username must be null without authentication."
            )
    elif system_mail["sender"] is not None or system_mail["smtp"] is not None:
        raise CitadelleError(
            "mail.system.sender and mail.system.smtp must be null when system mail "
            "is disabled."
        )

    identifiers: set[str] = set()
    for account in config.get("mail", {}).get("accounts", []):
        identifier = account["id"]
        if identifier in identifiers:
            raise CitadelleError(f"Duplicate mail account identifier: {identifier}")
        identifiers.add(identifier)
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", identifier):
            raise CitadelleError(
                f"mail.accounts.{identifier}: use only a-z, 0-9, _ and -."
            )
