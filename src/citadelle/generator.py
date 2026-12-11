from __future__ import annotations

import hashlib
import ipaddress
import json
import shlex
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .ddns import DDNS_PROVIDERS, provider_definition
from .errors import CitadelleError
from .io import atomic_write
from .secrets import missing_secret_paths
from .tls import dns_provider_definition
from .versions import VERSIONS_PATH, load_versions
from .wireguard import public_key as wireguard_public_key

TEMPLATES = Path(__file__).with_name("templates")
LUCARNE_DEPLOY_TIMEOUT = 1200


def _dotenv_quote(value: Any) -> str:
    text = str(value)
    if "\n" in text or "\r" in text or "\0" in text:
        raise CitadelleError(
            "A .env value cannot contain a line break or a null byte."
        )
    return "'" + text.replace("'", "\\'") + "'"


def _systemd_env_quote(value: Any) -> str:
    text = str(value)
    if "\n" in text or "\r" in text or "\0" in text:
        raise CitadelleError(
            "A systemd environment value cannot contain a line break "
            "or a null byte."
        )
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _host_is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _render_context(
    config: dict[str, Any], secrets: dict[str, Any], versions: dict[str, Any]
) -> dict[str, Any]:
    services = config["services"]
    web_services: list[dict[str, Any]] = []
    upstreams = {
        "nextcloud": "nextcloud:80",
        "vaultwarden": "vaultwarden:80",
        "uptime_kuma": "uptime-kuma:3001",
        "mcp": "nextcloud-mcp-server:8000",
    }
    ports: set[int] = set()
    aliases: set[str] = set()
    for name, upstream in upstreams.items():
        service = services[name]
        if not service["enabled"]:
            continue
        parsed = urlparse(service["endpoint"])
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        ports.add(port)
        if parsed.scheme == "https":
            ports.add(80)
        if parsed.hostname and not _host_is_ip(parsed.hostname):
            aliases.add(parsed.hostname)
        web_services.append(
            {
                "name": name,
                "address": service["endpoint"].rstrip("/"),
                "host": parsed.hostname,
                "port": port,
                "https": parsed.scheme == "https",
                "upstream": upstream,
            }
        )

    uid = config["installation"].get("service_uid")
    if uid is None and services["appapi"]["enabled"]:
        raise CitadelleError(
            "installation.service_uid is required when AppAPI uses rootless Docker."
        )

    wireguard = config["network"]["wireguard"]
    tls = config["access"]["tls"]
    system_mail = config["mail"]["system"]
    system_mail_sender_parts = (
        system_mail["sender"].rsplit("@", maxsplit=1) if system_mail["enabled"] else None
    )
    application_labels = {
        "bookmarks": "Bookmarks",
        "calendar": "Calendar",
        "contacts": "Contacts",
        "photos": "Photos",
    }
    nextcloud_applications = [
        {
            "id": application_id,
            "label": application_labels[application_id],
            "enabled": application["enabled"],
            "installable": application_id != "photos",
        }
        for application_id, application in services["nextcloud"]["applications"].items()
    ]
    wireguard_interface = ipaddress.ip_interface(wireguard["address"])
    server_private_key = secrets["secrets"]["wireguard"].get("server_private_key")
    tls_dns_provider = (
        dns_provider_definition(tls.get("dns_provider")) if tls["mode"] == "dns" else None
    )
    if tls_dns_provider is not None:
        tls_dns_provider = {
            **tls_dns_provider,
            "caddy_module_version": versions["caddy_dns_modules"][tls["dns_provider"]],
        }

    return {
        "config": config,
        "versions": versions,
        "docker_packages": " ".join(
            f"{name}={version}" for name, version in versions["docker_packages"].items()
        ),
        "secret": secrets["secrets"],
        "services": services,
        "ddns_provider": provider_definition(config["network"]["ddns"]["provider"]),
        "tls_dns_provider": tls_dns_provider,
        "web_services": web_services,
        "caddy_ports": sorted(ports),
        "caddy_aliases": sorted(aliases),
        "requires_privileged_ports": any(port < 1024 for port in ports),
        "nextcloud_host": urlparse(services["nextcloud"]["endpoint"]).hostname,
        "nextcloud_url": services["nextcloud"]["endpoint"].rstrip("/"),
        "data_directory": config["installation"]["data_directory"].rstrip("/"),
        "install_directory": config["installation"]["directory"].rstrip("/"),
        "wireguard_server_public_key": (
            wireguard_public_key(server_private_key) if server_private_key else None
        ),
        "wireguard_server_allowed_ip": f"{wireguard_interface.ip}/32",
        "wireguard_server_ip": str(wireguard_interface.ip),
        "wireguard_network": str(wireguard_interface.network),
        "system_mail_from_address": (
            system_mail_sender_parts[0] if system_mail_sender_parts else None
        ),
        "system_mail_domain": (
            system_mail_sender_parts[1] if system_mail_sender_parts else None
        ),
        "nextcloud_applications": nextcloud_applications,
        "lucarne_deploy_timeout": LUCARNE_DEPLOY_TIMEOUT,
    }


def generate_bundle(
    config: dict[str, Any], secrets: dict[str, Any], destination: Path
) -> dict[str, Any]:
    missing = missing_secret_paths(config, secrets)
    if missing:
        raise CitadelleError("Missing required secrets:\n- " + "\n- ".join(missing))

    versions = load_versions()

    if destination.exists():
        # Only a previous bundle is replaced, so that a mistyped output path never
        # deletes unrelated files.
        if not destination.is_dir() or (
            any(destination.iterdir()) and not (destination / "manifest.json").is_file()
        ):
            raise CitadelleError(
                f"{destination} exists and is not a Citadelle bundle: "
                "choose another output directory."
            )
        shutil.rmtree(destination)
    destination.mkdir(parents=True)

    environment = Environment(
        loader=FileSystemLoader(TEMPLATES),
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
    )
    environment.filters["shellquote"] = shlex.quote
    environment.filters["dotenvquote"] = _dotenv_quote
    environment.filters["systemd_env_quote"] = _systemd_env_quote
    context = _render_context(config, secrets, versions)
    ddns_provider = context["ddns_provider"] or DDNS_PROVIDERS["infomaniak"]

    files: dict[str, tuple[str, int]] = {
        "POST_INSTALL.md": ("post-install/POST_INSTALL.md.j2", 0o600),
        "RECOVERY.md": ("recovery/RECOVERY.md.j2", 0o600),
        "services/caddy/compose.yml": ("caddy/compose.yml.j2", 0o644),
        "services/caddy/Dockerfile": ("caddy/Dockerfile.j2", 0o644),
        "services/caddy/Caddyfile": ("caddy/Caddyfile.j2", 0o644),
        "services/caddy/caddy.env": ("caddy/caddy.env.j2", 0o600),
        "services/nextcloud/compose.yml": ("nextcloud/compose.yml.j2", 0o644),
        "services/nextcloud/nextcloud.env": ("nextcloud/nextcloud.env.j2", 0o600),
        "services/nextcloud/nextcloud-db.env": ("nextcloud/nextcloud-db.env.j2", 0o600),
        "services/nextcloud/appapi-harp.env": ("nextcloud/appapi-harp.env.j2", 0o600),
        "services/vaultwarden/compose.yml": ("vaultwarden/compose.yml.j2", 0o644),
        "services/vaultwarden/vaultwarden.env": ("vaultwarden/vaultwarden.env.j2", 0o600),
        "services/uptime-kuma/compose.yml": ("uptime-kuma/compose.yml.j2", 0o644),
        "services/nextcloud-mcp-server/compose.yml": ("mcp/compose.yml.j2", 0o644),
        "services/nextcloud-mcp-server/nextcloud-mcp-server.env": ("mcp/mcp.env.j2", 0o600),
        "scripts/install.sh": ("scripts/install.sh.j2", 0o700),
        "scripts/verify.sh": ("scripts/verify.sh.j2", 0o700),
        "scripts/configure-nextcloud.sh": ("scripts/configure-nextcloud.sh.j2", 0o700),
        "scripts/configure-vaultwarden.py": (
            "scripts/configure-vaultwarden.py.j2",
            0o700,
        ),
        "host/docker-daemon.json": ("host/docker-daemon.json.j2", 0o644),
        "host/citadelle-backup.sh": ("backup/citadelle-backup.sh.j2", 0o700),
        "host/citadelle-backup.service": ("backup/citadelle-backup.service.j2", 0o644),
        "host/restic-password": ("backup/restic-password.j2", 0o600),
        "host/citadelle-maintenance.service": (
            "maintenance/citadelle-maintenance.service.j2",
            0o644,
        ),
        "host/citadelle-maintenance.timer": (
            "maintenance/citadelle-maintenance.timer.j2",
            0o644,
        ),
        "host/citadelle-update-system": (
            "maintenance/citadelle-update-system.sh.j2",
            0o700,
        ),
        "host/52citadelle-unattended-upgrades": (
            "maintenance/citadelle-apt.conf.j2",
            0o644,
        ),
        "host/ddns.env": ("ddns/ddns.env.j2", 0o600),
        "host/citadelle-ddns-update": (ddns_provider["updater_template"], 0o700),
        "host/citadelle-ddns.service": ("ddns/citadelle-ddns.service.j2", 0o644),
        "host/citadelle-ddns.timer": ("ddns/citadelle-ddns.timer.j2", 0o644),
        "host/wireguard.conf": ("wireguard/wg.conf.j2", 0o600),
        "host/citadelle-dnsmasq.conf": ("network/dnsmasq.conf.j2", 0o644),
        "host/citadelle-firewall.nft": ("network/firewall.nft.j2", 0o600),
        "host/citadelle-firewall-apply": (
            "network/citadelle-firewall-apply.sh.j2",
            0o700,
        ),
        "host/citadelle-firewall.service": (
            "network/citadelle-firewall.service.j2",
            0o644,
        ),
    }

    for relative_path, (template_name, mode) in files.items():
        if not _should_emit(relative_path, config):
            continue
        content = environment.get_template(template_name).render(**context)
        atomic_write(destination / relative_path, content, mode)

    client_template = environment.get_template("wireguard/client.conf.j2")
    for peer in config["network"]["wireguard"]["peers"]:
        content = client_template.render(**context, peer=peer)
        atomic_write(
            destination / f"clients/wireguard/{peer['id']}.conf.example",
            content,
            0o600,
        )

    atomic_write(
        destination / "citadelle.yml",
        yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
        0o600,
    )
    atomic_write(
        destination / "versions.yml",
        VERSIONS_PATH.read_text(encoding="utf-8"),
        0o600,
    )
    atomic_write(
        destination / "citadelle.secrets.yml",
        yaml.safe_dump(secrets, allow_unicode=True, sort_keys=False),
        0o600,
    )

    manifest = _build_manifest(destination, config, versions)
    atomic_write(
        destination / "manifest.json",
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        0o600,
    )
    atomic_write(
        destination / "SHA256SUMS",
        _build_checksums(destination),
        0o600,
    )
    return manifest


def _should_emit(path: str, config: dict[str, Any]) -> bool:
    services = config["services"]
    if path.startswith("services/vaultwarden/"):
        return services["vaultwarden"]["enabled"]
    if path.startswith("services/uptime-kuma/"):
        return services["uptime_kuma"]["enabled"]
    if path.startswith("services/nextcloud-mcp-server/"):
        return services["mcp"]["enabled"]
    if path.endswith("appapi-harp.env"):
        return services["appapi"]["enabled"]
    if path in {
        "host/citadelle-backup.sh",
        "host/citadelle-backup.service",
        "host/restic-password",
    }:
        return config["backup"]["enabled"]
    if path in {"host/citadelle-maintenance.service", "host/citadelle-maintenance.timer"}:
        return config["backup"]["enabled"] or config["installation"]["automatic_updates"][
            "enabled"
        ]
    if path in {"host/citadelle-update-system", "host/52citadelle-unattended-upgrades"}:
        return config["installation"]["automatic_updates"]["enabled"]
    if path.startswith("host/citadelle-ddns") or path == "host/ddns.env":
        return config["network"]["ddns"]["enabled"]
    return True


def _build_manifest(
    destination: Path, config: dict[str, Any], versions: dict[str, Any]
) -> dict[str, Any]:
    files: dict[str, str] = {}
    for path in sorted(destination.rglob("*")):
        if not path.is_file() or path.name == "manifest.json":
            continue
        relative = path.relative_to(destination).as_posix()
        files[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {
        "format": 1,
        "instance": config["instance"]["name"],
        "images": versions["images"],
        "docker_packages": versions["docker_packages"],
        "files": files,
    }


def _build_checksums(destination: Path) -> str:
    lines: list[str] = []
    for path in sorted(destination.rglob("*")):
        if not path.is_file() or path.name == "SHA256SUMS":
            continue
        relative = path.relative_to(destination).as_posix()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {relative}")
    return "\n".join(lines) + "\n"
