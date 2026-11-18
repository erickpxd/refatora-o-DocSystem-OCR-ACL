from __future__ import annotations

import sqlite3

from legacy_db import applied_versions
from legacy_db import column_names
from legacy_db import create_legacy_database
from legacy_db import fetch_row

from search_service.infrastructure.migrations import run_migrations

EXPANDED_COLUMNS = {
    "correspondent",
    "document_type",
    "created",
    "added",
    "modified",
    "owner_id",
}


def _migrate(path) -> list[int]:
    connection = sqlite3.connect(path)
    try:
        return run_migrations(connection)
    finally:
        connection.close()


def test_fresh_database_applies_every_migration(tmp_path) -> None:
    database = tmp_path / "fresh.db"

    assert _migrate(database) == [1, 2]
    assert applied_versions(database) == [1, 2]
    assert EXPANDED_COLUMNS <= column_names(database)


def test_legacy_database_is_upgraded_without_data_loss(tmp_path) -> None:
    database = tmp_path / "legacy.db"
    create_legacy_database(
        database,
        rows=[
            ("legacy-42", "Contrato antigo", "conteúdo preservado do OCR", ["fiscal"])
        ],
    )

    assert _migrate(database) == [1, 2]
    assert EXPANDED_COLUMNS <= column_names(database)

    row = fetch_row(database, "legacy-42")
    assert row is not None
    assert row["title"] == "Contrato antigo"
    assert row["content"] == "conteúdo preservado do OCR"
    # Plain string tags are rewritten as structured tags, names preserved.
    assert row["tags_json"] == '[{"id": null, "name": "fiscal"}]'


def test_migrations_are_idempotent_and_safe_to_rerun(tmp_path) -> None:
    database = tmp_path / "legacy.db"
    create_legacy_database(
        database,
        rows=[("legacy-42", "Contrato antigo", "conteúdo", ["fiscal", "juridico"])],
    )
    _migrate(database)

    assert _migrate(database) == []
    assert applied_versions(database) == [1, 2]

    row = fetch_row(database, "legacy-42")
    assert row is not None
    assert row["content"] == "conteúdo"
    assert row["tags_json"] == (
        '[{"id": null, "name": "fiscal"}, {"id": null, "name": "juridico"}]'
    )


def test_unrecorded_migration_is_reapplied_without_data_loss(tmp_path) -> None:
    """A crash between DDL and the version record resumes on the next run."""
    database = tmp_path / "legacy.db"
    create_legacy_database(
        database,
        rows=[("legacy-42", "Contrato antigo", "conteúdo", ["fiscal"])],
    )
    _migrate(database)
    connection = sqlite3.connect(database)
    try:
        connection.execute("DELETE FROM schema_migrations")
        connection.commit()
    finally:
        connection.close()

    assert _migrate(database) == [1, 2]
    row = fetch_row(database, "legacy-42")
    assert row is not None
    assert row["content"] == "conteúdo"
    assert row["tags_json"] == '[{"id": null, "name": "fiscal"}]'
