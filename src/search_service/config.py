"""Configuração do Search Service por variáveis de ambiente."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_BULK_MAX_ITEMS = 500
DEFAULT_BULK_MAX_BYTES = 10 * 1024 * 1024
# Every other request body: one document of up to 5,000,000 characters fits, and
# it matches the 10 MiB upload cap of the monolith's OCR ACL.
DEFAULT_MAX_BODY_BYTES = 10 * 1024 * 1024
# Request line target (path + query string) of any request.
DEFAULT_MAX_QUERY_STRING_BYTES = 16 * 1024
# Rate limiting: fixed windows, counted per client IP and per token. The defaults
# (50 and 100 requests per second sustained) leave room for local Compose load
# tests and backfills while stopping a runaway loop within a minute.
DEFAULT_RATE_LIMIT_WINDOW_SECONDS = 60
DEFAULT_RATE_LIMIT_TOKEN_REQUESTS = 3000
DEFAULT_RATE_LIMIT_IP_REQUESTS = 6000

# Audit log: mutations and auth failures are always recorded; successful reads
# are sampled (0 = never) and carry no query text.
DEFAULT_AUDIT_READ_SAMPLE_RATE = 0.0
DEFAULT_AUDIT_MAX_DOCUMENT_IDS = 100

# Threads that run SQLite calls. The work is CPU-bound Python, so a small pool
# beats a large one (docs/adr/0004-offload-sqlite-io-from-the-event-loop.md).
DEFAULT_DB_WORKERS = 2

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
DEFAULT_LOG_LEVEL = "INFO"


def _log_level_from_env(name: str, default: str) -> str:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().upper()
    if value not in LOG_LEVELS:
        raise ValueError(f"{name} must be one of {', '.join(LOG_LEVELS)}, got {raw!r}")
    return value


def _rate_from_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} must be between 0 and 1, got {value}")
    return value


def _bool_from_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false, got {raw!r}")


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


def _tokens_from_env(name: str) -> tuple[str, ...]:
    """Reads a comma-separated list of secrets, ignoring blanks.

    Several values let a secret be rotated without downtime: the old and the new
    one are accepted together until every client has switched.
    """
    raw = os.getenv(name, "")
    return tuple(token for token in (part.strip() for part in raw.split(",")) if token)


@dataclass(frozen=True, slots=True)
class Settings:
    # Shared secrets by scope. ``legacy_tokens`` (SEARCH_SERVICE_TOKEN) grant both
    # scopes; ``read_tokens`` only query; ``write_tokens`` only index/delete/sync.
    legacy_tokens: tuple[str, ...]
    read_tokens: tuple[str, ...]
    write_tokens: tuple[str, ...]
    database_path: str
    # Upper bounds for POST /api/v1/search/index/bulk: documents per batch and
    # request body size in bytes.
    bulk_max_items: int = DEFAULT_BULK_MAX_ITEMS
    bulk_max_bytes: int = DEFAULT_BULK_MAX_BYTES
    # Body cap of every route except bulk, and the query string cap of all routes.
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES
    max_query_string_bytes: int = DEFAULT_MAX_QUERY_STRING_BYTES
    db_workers: int = DEFAULT_DB_WORKERS
    log_level: str = DEFAULT_LOG_LEVEL
    metrics_enabled: bool = True
    audit_enabled: bool = True
    audit_read_sample_rate: float = DEFAULT_AUDIT_READ_SAMPLE_RATE
    audit_max_document_ids: int = DEFAULT_AUDIT_MAX_DOCUMENT_IDS
    rate_limit_enabled: bool = True
    rate_limit_window_seconds: int = DEFAULT_RATE_LIMIT_WINDOW_SECONDS
    rate_limit_token_requests: int = DEFAULT_RATE_LIMIT_TOKEN_REQUESTS
    rate_limit_ip_requests: int = DEFAULT_RATE_LIMIT_IP_REQUESTS

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            legacy_tokens=_tokens_from_env("SEARCH_SERVICE_TOKEN"),
            read_tokens=_tokens_from_env("SEARCH_SERVICE_READ_TOKEN"),
            write_tokens=_tokens_from_env("SEARCH_SERVICE_WRITE_TOKEN"),
            database_path=os.getenv(
                "SEARCH_SERVICE_DB_PATH", "/tmp/paperless-search/search.db"
            ),
            bulk_max_items=_positive_int_from_env(
                "SEARCH_BULK_MAX_ITEMS", DEFAULT_BULK_MAX_ITEMS
            ),
            bulk_max_bytes=_positive_int_from_env(
                "SEARCH_BULK_MAX_BYTES", DEFAULT_BULK_MAX_BYTES
            ),
            max_body_bytes=_positive_int_from_env(
                "SEARCH_MAX_BODY_BYTES", DEFAULT_MAX_BODY_BYTES
            ),
            max_query_string_bytes=_positive_int_from_env(
                "SEARCH_MAX_QUERY_STRING_BYTES", DEFAULT_MAX_QUERY_STRING_BYTES
            ),
            db_workers=_positive_int_from_env("SEARCH_DB_WORKERS", DEFAULT_DB_WORKERS),
            log_level=_log_level_from_env(
                "SEARCH_SERVICE_LOG_LEVEL", DEFAULT_LOG_LEVEL
            ),
            metrics_enabled=_bool_from_env("SEARCH_METRICS_ENABLED", True),
            audit_enabled=_bool_from_env("SEARCH_AUDIT_ENABLED", True),
            audit_read_sample_rate=_rate_from_env(
                "SEARCH_AUDIT_READ_SAMPLE_RATE", DEFAULT_AUDIT_READ_SAMPLE_RATE
            ),
            audit_max_document_ids=_positive_int_from_env(
                "SEARCH_AUDIT_MAX_DOCUMENT_IDS", DEFAULT_AUDIT_MAX_DOCUMENT_IDS
            ),
            rate_limit_enabled=_bool_from_env("SEARCH_RATE_LIMIT_ENABLED", True),
            rate_limit_window_seconds=_positive_int_from_env(
                "SEARCH_RATE_LIMIT_WINDOW_SECONDS", DEFAULT_RATE_LIMIT_WINDOW_SECONDS
            ),
            rate_limit_token_requests=_positive_int_from_env(
                "SEARCH_RATE_LIMIT_TOKEN_REQUESTS", DEFAULT_RATE_LIMIT_TOKEN_REQUESTS
            ),
            rate_limit_ip_requests=_positive_int_from_env(
                "SEARCH_RATE_LIMIT_IP_REQUESTS", DEFAULT_RATE_LIMIT_IP_REQUESTS
            ),
        )
