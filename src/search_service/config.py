"""Configuração do Search Service por variáveis de ambiente."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_BULK_MAX_ITEMS = 500
DEFAULT_BULK_MAX_BYTES = 10 * 1024 * 1024


def _positive_int_from_env(name: str, default: int) -> int:
    """Reads a strictly positive integer, failing loudly on a bad value."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None
    if value < 1:
        raise ValueError(f"{name} must be at least 1, got {value}")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    api_token: str
    database_path: str
    # Upper bounds for POST /api/v1/search/index/bulk: documents per batch and
    # request body size in bytes.
    bulk_max_items: int = DEFAULT_BULK_MAX_ITEMS
    bulk_max_bytes: int = DEFAULT_BULK_MAX_BYTES

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            api_token=os.getenv("SEARCH_SERVICE_TOKEN", ""),
            database_path=os.getenv(
                "SEARCH_SERVICE_DB_PATH", "/tmp/paperless-search/search.db"
            ),
            bulk_max_items=_positive_int_from_env(
                "SEARCH_BULK_MAX_ITEMS", DEFAULT_BULK_MAX_ITEMS
            ),
            bulk_max_bytes=_positive_int_from_env(
                "SEARCH_BULK_MAX_BYTES", DEFAULT_BULK_MAX_BYTES
            ),
        )
