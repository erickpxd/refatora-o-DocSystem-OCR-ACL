"""Source version handling for change events.

A version is the ISO-8601 instant of a change in Paperless. Versions are
compared as instants, not as strings, so ``2026-01-01T12:00:00+02:00`` and
``2026-01-01T10:00:00Z`` are the same version. A timestamp without an offset is
read as UTC.
"""

from __future__ import annotations

from datetime import UTC
from datetime import datetime


def parse_version(value: str | None) -> datetime | None:
    """Aware UTC datetime for a version string, or ``None`` if unusable."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def format_version(version: datetime) -> str:
    """Canonical UTC ISO-8601 form stored for versions the service writes."""
    return version.astimezone(UTC).isoformat()
