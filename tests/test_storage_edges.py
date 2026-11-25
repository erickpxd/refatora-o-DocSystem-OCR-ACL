"""Storage edge cases: odd stored tags, failed migrations, an unusable database."""

from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from search_service.infrastructure import migrations
from search_service.infrastructure.migrations import applied_versions
from search_service.infrastructure.migrations import run_migrations
from search_service.infrastructure.repositories import SqliteSearchRepository


@pytest.fixture
def repo(tmp_path) -> SqliteSearchRepository:
    return SqliteSearchRepository(str(tmp_path / "search.db"))


def store_raw_tags(repo: SqliteSearchRepository, raw: str) -> None:
    with repo._connect() as connection:
        connection.execute(
            "INSERT INTO search_documents (document_id, title, content, tags_json) "
            "VALUES ('d1', 'titulo', 'corpo', ?)",
            (raw,),
        )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('["fiscal", "rh"]', [(None, "fiscal"), (None, "rh")]),
        ('[{"id": 3, "name": "fiscal"}]', [(3, "fiscal")]),
        ('[{"id": 4}]', [(4, "")]),
        ("not json", []),
        ('{"id": 1}', []),
        ("[]", []),
    ],
    ids=["legacy-strings", "structured", "nameless", "garbage", "not-a-list", "empty"],
)
def test_stored_tags_in_any_shape_are_read_back(repo, raw, expected) -> None:
    store_raw_tags(repo, raw)

    doc = asyncio.run(repo.get("d1"))

    assert doc is not None
    assert [(tag.id, tag.name) for tag in doc.tags] == expected


def test_migrations_normalize_legacy_tags_and_skip_unreadable_ones(tmp_path) -> None:
    path = tmp_path / "legacy.db"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE search_documents (document_id TEXT PRIMARY KEY, title TEXT "
        "NOT NULL, content TEXT NOT NULL, tags_json TEXT NOT NULL, "
        "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    rows = {
        "legacy": '["fiscal", {"id": 2}]',
        "garbage": "not json",
        "scalar": '"fiscal"',
    }
    for document_id, raw in rows.items():
        connection.execute(
            "INSERT INTO search_documents (document_id, title, content, tags_json) "
            "VALUES (?, 't', 'c', ?)",
            (document_id, raw),
        )
    connection.commit()

    run_migrations(connection)

    stored = dict(
        connection.execute("SELECT document_id, tags_json FROM search_documents")
    )
    connection.close()
    assert json.loads(stored["legacy"]) == [
        {"id": None, "name": "fiscal"},
        {"id": 2, "name": ""},
    ]
    assert stored["garbage"] == "not json"
    assert stored["scalar"] == '"fiscal"'


def test_a_failing_migration_rolls_back_and_is_not_recorded(
    tmp_path, monkeypatch
) -> None:
    connection = sqlite3.connect(tmp_path / "search.db")
    run_migrations(connection)
    before = applied_versions(connection)

    def broken(db: sqlite3.Connection) -> None:
        db.execute("CREATE TABLE half_done (id INTEGER)")
        raise RuntimeError("boom")

    monkeypatch.setattr(migrations, "MIGRATIONS", ((999, broken),))

    with pytest.raises(RuntimeError, match="boom"):
        run_migrations(connection)

    tables = {
        name
        for (name,) in connection.execute("SELECT name FROM sqlite_master")
        if name == "half_done"
    }
    assert tables == set()
    assert applied_versions(connection) == before
    connection.close()


def test_ping_reports_an_unusable_database_instead_of_raising(repo) -> None:
    def broken() -> sqlite3.Connection:
        raise sqlite3.OperationalError("unable to open database file")

    repo._connect = broken  # type: ignore[method-assign]

    assert asyncio.run(repo.ping()) is False
