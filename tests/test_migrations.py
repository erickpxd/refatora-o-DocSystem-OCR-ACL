from __future__ import annotations

import asyncio
import sqlite3

from legacy_db import applied_versions
from legacy_db import column_names
from legacy_db import create_legacy_database
from legacy_db import fetch_row
from search_service.domain.models import SearchDocument
from search_service.domain.models import TagRef
from search_service.infrastructure.migrations import run_migrations
from search_service.infrastructure.repositories import SqliteSearchRepository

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

    assert _migrate(database) == [1, 2, 3, 4]
    assert applied_versions(database) == [1, 2, 3, 4]
    assert EXPANDED_COLUMNS <= column_names(database)


def test_legacy_database_is_upgraded_without_data_loss(tmp_path) -> None:
    database = tmp_path / "legacy.db"
    create_legacy_database(
        database,
        rows=[
            ("legacy-42", "Contrato antigo", "conteúdo preservado do OCR", ["fiscal"])
        ],
    )

    assert _migrate(database) == [1, 2, 3, 4]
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
    assert applied_versions(database) == [1, 2, 3, 4]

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

    assert _migrate(database) == [1, 2, 3, 4]
    row = fetch_row(database, "legacy-42")
    assert row is not None
    assert row["content"] == "conteúdo"
    assert row["tags_json"] == '[{"id": null, "name": "fiscal"}]'


def _expanded_document() -> SearchDocument:
    return SearchDocument(
        document_id="doc-9",
        title="Nota fiscal",
        content="Compra de equipamento",
        tags=[TagRef(id=7, name="financeiro")],
        correspondent="Globex Indústria",
        document_type="Fatura",
        created="2026-01-02",
        added="2026-01-03T10:00:00Z",
        modified="2026-01-04T11:30:00Z",
        owner_id=3,
    )


def test_repository_migrates_on_startup_and_reads_back_fields(tmp_path) -> None:
    database = tmp_path / "search.db"
    repo = SqliteSearchRepository(str(database))

    asyncio.run(repo.index(_expanded_document()))

    assert applied_versions(database) == [1, 2, 3, 4]
    stored = asyncio.run(repo.get("doc-9"))
    assert stored is not None
    assert stored.correspondent == "Globex Indústria"
    assert stored.document_type == "Fatura"
    assert stored.created == "2026-01-02"
    assert stored.added == "2026-01-03T10:00:00Z"
    assert stored.modified == "2026-01-04T11:30:00Z"
    assert stored.owner_id == 3
    assert stored.tags == [TagRef(id=7, name="financeiro")]
    assert asyncio.run(repo.get("missing")) is None


def test_reindex_after_migration_persists_expanded_fields(tmp_path) -> None:
    database = tmp_path / "legacy.db"
    create_legacy_database(
        database,
        rows=[
            ("doc-9", "Versão antiga", "conteúdo antigo", []),
            ("legacy-42", "Contrato antigo", "conteúdo preservado", ["fiscal"]),
        ],
    )
    repo = SqliteSearchRepository(str(database))

    asyncio.run(repo.index(_expanded_document()))

    assert applied_versions(database) == [1, 2, 3, 4]
    stored = asyncio.run(repo.get("doc-9"))
    assert stored is not None
    assert stored.title == "Nota fiscal"
    assert stored.correspondent == "Globex Indústria"
    assert stored.tags == [TagRef(id=7, name="financeiro")]

    # Legacy rows that were not re-indexed keep their original projection.
    untouched = asyncio.run(repo.get("legacy-42"))
    assert untouched is not None
    assert untouched.content == "conteúdo preservado"
    assert untouched.correspondent is None
    assert untouched.tags == [TagRef(id=None, name="fiscal")]


def test_search_matches_correspondent_and_document_type(tmp_path) -> None:
    repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    asyncio.run(repo.index(_expanded_document()))

    by_correspondent = asyncio.run(repo.search("Globex"))
    by_document_type = asyncio.run(repo.search("Fatura"))

    assert [hit.document_id for hit in by_correspondent.hits] == ["doc-9"]
    assert [hit.document_id for hit in by_document_type.hits] == ["doc-9"]


def _fts_rows(path) -> dict[int, tuple]:
    connection = sqlite3.connect(path)
    try:
        return {
            row[0]: row[1:]
            for row in connection.execute(
                "SELECT rowid, title, content, tags, correspondent, document_type "
                "FROM search_fts"
            )
        }
    finally:
        connection.close()


def test_fts_migration_backfills_existing_rows(tmp_path) -> None:
    database = tmp_path / "legacy.db"
    create_legacy_database(
        database,
        rows=[("legacy-42", "Contrato antigo", "conteúdo", ["fiscal", "rh"])],
    )

    _migrate(database)

    assert list(_fts_rows(database).values()) == [
        ("Contrato antigo", "conteúdo", "fiscal rh", "", "")
    ]


def test_fts_migration_rebuild_does_not_duplicate_rows(tmp_path) -> None:
    database = tmp_path / "legacy.db"
    create_legacy_database(database, rows=[("a", "Titulo", "corpo", [])])
    _migrate(database)
    connection = sqlite3.connect(database)
    try:
        connection.execute("DELETE FROM schema_migrations WHERE version = 3")
        connection.commit()
    finally:
        connection.close()

    assert _migrate(database) == [3]
    assert len(_fts_rows(database)) == 1


def test_index_and_delete_keep_the_fts_table_in_sync(tmp_path) -> None:
    database = tmp_path / "search.db"
    repo = SqliteSearchRepository(str(database))

    asyncio.run(repo.index(_expanded_document()))
    assert list(_fts_rows(database).values()) == [
        (
            "Nota fiscal",
            "Compra de equipamento",
            "financeiro",
            "Globex Indústria",
            "Fatura",
        )
    ]

    updated = _expanded_document()
    updated.title = "Nota revisada"
    asyncio.run(repo.index(updated))
    rows = list(_fts_rows(database).values())
    assert len(rows) == 1
    assert rows[0][0] == "Nota revisada"

    assert asyncio.run(repo.delete("doc-9")) is True
    assert _fts_rows(database) == {}
    assert asyncio.run(repo.delete("doc-9")) is False


def test_tombstone_table_is_created_by_migration_4(tmp_path) -> None:
    database = tmp_path / "search.db"

    _migrate(database)

    connection = sqlite3.connect(database)
    try:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(search_tombstones)")
        }
    finally:
        connection.close()
    assert columns == {"document_id", "version", "deleted_at"}


def test_tombstone_migration_keeps_existing_tombstones_on_rerun(tmp_path) -> None:
    database = tmp_path / "search.db"
    _migrate(database)
    connection = sqlite3.connect(database)
    try:
        connection.execute(
            "INSERT INTO search_tombstones (document_id, version) VALUES ('a', 'v')"
        )
        connection.execute("DELETE FROM schema_migrations WHERE version = 4")
        connection.commit()
    finally:
        connection.close()

    assert _migrate(database) == [4]

    connection = sqlite3.connect(database)
    try:
        rows = connection.execute(
            "SELECT document_id FROM search_tombstones"
        ).fetchall()
    finally:
        connection.close()
    assert rows == [("a",)]
