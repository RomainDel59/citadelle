from __future__ import annotations

from typing import Any

DDNS_PROVIDERS: dict[str, dict[str, Any]] = {
    "infomaniak": {
        "updater_template": "ddns/providers/infomaniak/update.sh.j2",
        "credentials": {
            "username": {
                "environment": "DDNS_USERNAME",
                "label": "Infomaniak DDNS username",
            },
            "password": {
                "environment": "DDNS_PASSWORD",
                "label": "Infomaniak DDNS password",
            },
        },
    }
}


def provider_names() -> list[str]:
    return sorted(DDNS_PROVIDERS)


def provider_definition(name: str | None) -> dict[str, Any] | None:
    if name is None:
        return None
    return DDNS_PROVIDERS.get(name)
