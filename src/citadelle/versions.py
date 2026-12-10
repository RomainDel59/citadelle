from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .errors import CitadelleError
from .io import load_yaml
from .tls import TLS_DNS_PROVIDERS

VERSIONS_PATH = Path(__file__).with_name("versions.yml")

IMAGE_NAMES = (
    "caddy",
    "caddy_builder",
    "nextcloud",
    "mariadb",
    "vaultwarden",
    "uptime_kuma",
    "appapi_harp",
    "nextcloud_mcp_server",
)
FLOATING_TAGS = {"latest", "release", "main", "master", "stable"}
VERSION_PATTERN = re.compile(r"[0-9]+(\.[0-9]+)*")
MODULE_VERSION_PATTERN = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
DOCKER_PACKAGE_NAMES = (
    "docker-ce",
    "docker-ce-cli",
    "docker-ce-rootless-extras",
    "containerd.io",
    "docker-buildx-plugin",
    "docker-compose-plugin",
)
DEBIAN_VERSION_PATTERN = re.compile(r"(?:[0-9]+:)?[0-9][A-Za-z0-9.+~-]*")


def load_versions(path: Path = VERSIONS_PATH) -> dict[str, Any]:
    versions = load_yaml(path)
    _validate_images(versions.get("images"))
    _validate_caddy_dns_modules(versions.get("caddy_dns_modules"))
    _validate_docker_packages(versions.get("docker_packages"))
    _validate_lucarne(versions.get("lucarne"))
    unknown = sorted(
        set(versions) - {"images", "caddy_dns_modules", "docker_packages", "lucarne"}
    )
    if unknown:
        raise CitadelleError("versions.yml contains unknown entries: " + ", ".join(unknown))
    nextcloud_version = image_tag_version(versions["images"]["nextcloud"])
    if nextcloud_version is None:
        raise CitadelleError(
            "versions.yml: images.nextcloud must use a tag starting with its full "
            "version, such as nextcloud:35.0.1-apache."
        )
    versions["nextcloud_version"] = nextcloud_version
    versions["nextcloud_major"] = int(nextcloud_version.split(".", maxsplit=1)[0])
    return versions


def image_tag_version(reference: str) -> str | None:
    last_segment = reference.split("@", maxsplit=1)[0].rsplit("/", maxsplit=1)[-1]
    if ":" not in last_segment:
        return None
    tag = last_segment.rsplit(":", maxsplit=1)[-1]
    match = re.match(r"([0-9]+\.[0-9]+\.[0-9]+)(?:$|[^0-9.])", tag)
    return match.group(1) if match else None


def _validate_images(images: Any) -> None:
    if not isinstance(images, dict):
        raise CitadelleError("versions.yml must contain an images section.")
    missing = [name for name in IMAGE_NAMES if name not in images]
    if missing:
        raise CitadelleError("versions.yml: missing images: " + ", ".join(missing))
    unknown = sorted(set(images) - set(IMAGE_NAMES))
    if unknown:
        raise CitadelleError("versions.yml: unknown images: " + ", ".join(unknown))
    for name, reference in images.items():
        if not isinstance(reference, str) or not reference:
            raise CitadelleError(f"versions.yml: images.{name} must be a string.")
        if re.fullmatch(r".+@sha256:[0-9a-f]{64}", reference):
            continue
        last_segment = reference.rsplit("/", maxsplit=1)[-1]
        if ":" not in last_segment:
            raise CitadelleError(
                f"versions.yml: images.{name} must include a specific tag or digest."
            )
        tag = last_segment.rsplit(":", maxsplit=1)[-1].lower()
        if tag in FLOATING_TAGS:
            raise CitadelleError(
                f"versions.yml: images.{name} uses the forbidden floating tag {tag}."
            )


def _validate_caddy_dns_modules(modules: Any) -> None:
    if not isinstance(modules, dict):
        raise CitadelleError("versions.yml must contain a caddy_dns_modules section.")
    for provider in TLS_DNS_PROVIDERS:
        version = modules.get(provider)
        if not isinstance(version, str) or not MODULE_VERSION_PATTERN.fullmatch(version):
            raise CitadelleError(
                f"versions.yml: caddy_dns_modules.{provider} must be an exact version "
                "such as v1.0.2."
            )
    unknown = sorted(set(modules) - set(TLS_DNS_PROVIDERS))
    if unknown:
        raise CitadelleError(
            "versions.yml: unknown Caddy DNS modules: " + ", ".join(unknown)
        )


def _validate_docker_packages(packages: Any) -> None:
    if not isinstance(packages, dict):
        raise CitadelleError("versions.yml must contain a docker_packages section.")
    missing = [name for name in DOCKER_PACKAGE_NAMES if name not in packages]
    if missing:
        raise CitadelleError(
            "versions.yml: missing Docker packages: " + ", ".join(missing)
        )
    unknown = sorted(set(packages) - set(DOCKER_PACKAGE_NAMES))
    if unknown:
        raise CitadelleError(
            "versions.yml: unknown Docker packages: " + ", ".join(unknown)
        )
    for name, version in packages.items():
        if not isinstance(version, str) or not DEBIAN_VERSION_PATTERN.fullmatch(version):
            raise CitadelleError(
                f"versions.yml: docker_packages.{name} must be an exact Debian "
                "package version such as 5:29.10.1-1~debian.13~trixie."
            )


def _validate_lucarne(lucarne: Any) -> None:
    version = lucarne.get("minimum_version") if isinstance(lucarne, dict) else None
    if not isinstance(version, str) or not VERSION_PATTERN.fullmatch(version):
        raise CitadelleError(
            "versions.yml: lucarne.minimum_version must be a version such as 1.3.1."
        )
