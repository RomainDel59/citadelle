from __future__ import annotations

from typing import Any

TLS_DNS_PROVIDERS: dict[str, dict[str, Any]] = {
    "infomaniak": {
        "caddy_module": "github.com/caddy-dns/infomaniak",
    }
}


def dns_provider_names() -> list[str]:
    return sorted(TLS_DNS_PROVIDERS)


def dns_provider_definition(name: str | None) -> dict[str, Any] | None:
    if name is None:
        return None
    return TLS_DNS_PROVIDERS.get(name)
