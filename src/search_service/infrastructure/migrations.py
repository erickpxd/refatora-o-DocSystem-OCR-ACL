"""Versioned schema migrations for the search index.

Every schema change is a numbered migration recorded in ``schema_migrations``.
Startup applies only pending migrations, each one inside its own transaction,
so an interrupted run is resumed on the next start instead of silently
recreating the table and dropping data. The migration bodies are also written
to be re-runnable (``CREATE TABLE IF NOT EXISTS`` plus column guards), which
covers databases created before versioning existed.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from typing import Any

SCHEMA_MIGRATIONS_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

# Columns added by migration 2, in the shape ``name -> declaration``.
EXPANDED_COLUMNS: tuple[tuple[str, str], ...] = (
    ("correspondent", "TEXT"),
    ("document_type", "TEXT"),
    ("created", "TEXT"),
    ("added", "TEXT"),
    ("modified", "TEXT"),
    ("owner_id", "INTEGER"),
)


def _create_baseline_table(connection: sqlite3.Connection) -> None:
    """Migration 1: table as shipped before the schema was versioned."""
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS search_documents (
            document_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            tags_json TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def _normalize_tag(tag: Any) -> dict[str, Any]:
    """Coerce a stored tag into the structured ``{id, name}`` shape."""
    if isinstance(tag, dict):
        name = tag.get("name")
        return {"id": tag.get("id"), "name": "" if name is None else str(name)}
    return {"id": None, "name": str(tag)}


def _normalize_tags(connection: sqlite3.Connection) -> None:
    """Rewrite plain string tags as structured tags without losing names."""
    rows = connection.execute(
        "SELECT document_id, tags_json FROM search_documents"
    ).fetchall()
    for row in rows:
        try:
            stored = json.loads(row[1])
        except (TypeError, json.JSONDecodeError):
            continue
        if not isinstance(stored, list):
            continue
        normalized = [_normalize_tag(tag) for tag in stored]
        if normalized != stored:
            connection.execute(
                "UPDATE search_documents SET tags_json = ? WHERE document_id = ?",
                (json.dumps(normalized, ensure_ascii=False), row[0]),
            )


def _expand_document_fields(connection: sqlite3.Connection) -> None:
    """Migration 2: add Paperless fields and structure stored tags."""
    existing = {
        column[1]
        for column in connection.execute("PRAGMA table_info(search_documents)")
    }
    for name, declaration in EXPANDED_COLUMNS:
        if name not in existing:
            connection.execute(
                f"ALTER TABLE search_documents ADD COLUMN {name} {declaration}"
            )
    _normalize_tags(connection)


FTS_TABLE = "search_fts"


def _create_fts_index(connection: sqlite3.Connection) -> None:
    """Migration 3: FTS5 index over the searchable fields, backfilled.

    The table is derived data keyed by the ``rowid`` of ``search_documents``;
    it is rebuilt from scratch here so the step is safe to re-run.
    """
    try:
        connection.execute(
            f"""
            CREATE VIRTUAL TABLE IF NOT EXISTS {FTS_TABLE} USING fts5(
                title, content, tags, correspondent, document_type,
                tokenize = 'unicode61 remove_diacritics 2'
            )
            """
        )
    except sqlite3.OperationalError as error:
        raise RuntimeError(
            "SQLite was built without FTS5, which the search index requires"
        ) from error
    connection.execute(f"DELETE FROM {FTS_TABLE}")
    rows = connection.execute(
        "SELECT rowid, title, content, tags_json, correspondent, document_type "
        "FROM search_documents"
    ).fetchall()
    for rowid, title, content, tags_json, correspondent, document_type in rows:
        try:
            stored = json.loads(tags_json)
        except (TypeError, json.JSONDecodeError):
            stored = []
        names = [
            _normalize_tag(tag)["name"]
            for tag in (stored if isinstance(stored, list) else [])
        ]
        connection.execute(
            f"INSERT INTO {FTS_TABLE} "
            "(rowid, title, content, tags, correspondent, document_type) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                rowid,
                title,
                content,
                " ".join(name for name in names if name),
                correspondent or "",
                document_type or "",
            ),
        )


TOMBSTONE_TABLE = "search_tombstones"


def _create_tombstones(connection: sqlite3.Connection) -> None:
    """Migration 4: remember deletions so stale events cannot resurrect them.

    ``version`` is the source change instant, normalized to UTC ISO-8601.
    """
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {TOMBSTONE_TABLE} (
            document_id TEXT PRIMARY KEY,
            version TEXT NOT NULL,
            deleted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


MIGRATIONS: tuple[tuple[int, Callable[[sqlite3.Connection], None]], ...] = (
    (1, _create_baseline_table),
    (2, _expand_document_fields),
    (3, _create_fts_index),
    (4, _create_tombstones),
)


def applied_versions(connection: sqlite3.Connection) -> set[int]:
    """Versions already recorded as applied (empty before the first run)."""
    return {
        row[0] for row in connection.execute("SELECT version FROM schema_migrations")
    }


def run_migrations(connection: sqlite3.Connection) -> list[int]:
    """Apply pending migrations and return the versions applied now.

    Each migration runs in its own transaction together with its version
    record, so re-running after a crash repeats only the unfinished step.
    """
    previous_isolation = connection.isolation_level
    connection.isolation_level = None
    try:
        connection.execute(SCHEMA_MIGRATIONS_TABLE)
        if connection.in_transaction:
            connection.commit()
        already_applied = applied_versions(connection)
        applied_now: list[int] = []
        for version, migrate in MIGRATIONS:
            if version in already_applied:
                continue
            connection.execute("BEGIN")
            try:
                migrate(connection)
                connection.execute(
                    "INSERT INTO schema_migrations (version) VALUES (?)",
                    (version,),
                )
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            connection.execute("COMMIT")
            applied_now.append(version)
        return applied_now
    finally:
        connection.isolation_level = previous_isolation
