"""Helpers to build a pre-versioning search database for migration tests."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

LEGACY_SCHEMA = """
CREATE TABLE search_documents (
    document_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    tags_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""


def create_legacy_database(
    path: Path | str,
    rows: list[tuple[str, str, str, list[str]]] | None = None,
) -> None:
    """Creates the table exactly as the service shipped it before migrations."""
    connection = sqlite3.connect(path)
    try:
        connection.execute(LEGACY_SCHEMA)
        for document_id, title, content, tags in rows or []:
            connection.execute(
                "INSERT INTO search_documents "
                "(document_id, title, content, tags_json) VALUES (?, ?, ?, ?)",
                (document_id, title, content, json.dumps(tags)),
            )
        connection.commit()
    finally:
        connection.close()


def column_names(path: Path | str) -> set[str]:
    connection = sqlite3.connect(path)
    try:
        return {
            column[1]
            for column in connection.execute("PRAGMA table_info(search_documents)")
        }
    finally:
        connection.close()


def applied_versions(path: Path | str) -> list[int]:
    connection = sqlite3.connect(path)
    try:
        return [
            row[0]
            for row in connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ]
    finally:
        connection.close()


def fetch_row(path: Path | str, document_id: str) -> dict[str, Any] | None:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        row = connection.execute(
            "SELECT * FROM search_documents WHERE document_id = ?",
            (document_id,),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        connection.close()
