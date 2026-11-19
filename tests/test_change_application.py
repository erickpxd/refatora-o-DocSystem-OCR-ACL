"""Version-gated change application: idempotency, ordering and tombstones."""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest

from search_service.domain.models import ChangeEvent
from search_service.domain.models import ChangeResult
from search_service.domain.models import SearchDocument
from search_service.domain.versions import parse_version
from search_service.infrastructure.repositories import SqliteSearchRepository


@pytest.fixture
def repo(tmp_path) -> SqliteSearchRepository:
    return SqliteSearchRepository(str(tmp_path / "search.db"))


def at(value: str) -> datetime:
    parsed = parse_version(value)
    assert parsed is not None
    return parsed


def upsert(
    document_id: str, version: str, content: str = "corpo", **fields
) -> ChangeEvent:
    document = SearchDocument(
        document_id=document_id,
        title=f"Titulo {document_id}",
        content=content,
        **fields,
    )
    return ChangeEvent(
        kind="upsert", document_id=document_id, version=at(version), document=document
    )


def delete(document_id: str, version: str) -> ChangeEvent:
    return ChangeEvent(kind="delete", document_id=document_id, version=at(version))


def apply(repo: SqliteSearchRepository, event: ChangeEvent) -> ChangeResult:
    return asyncio.run(repo.apply_change(event))


def content_of(repo: SqliteSearchRepository, document_id: str) -> str | None:
    stored = asyncio.run(repo.get(document_id))
    return stored.content if stored else None


def tombstones(repo: SqliteSearchRepository) -> dict[str, str]:
    with repo._connect() as connection:
        rows = connection.execute("SELECT document_id, version FROM search_tombstones")
        return {row[0]: row[1] for row in rows}


def found(repo: SqliteSearchRepository, term: str) -> list[str]:
    page = asyncio.run(repo.search(term, limit=100))
    return sorted(hit.document_id for hit in page.hits)


def test_create_event_indexes_the_document_and_records_its_version(
    repo: SqliteSearchRepository,
) -> None:
    result = apply(repo, upsert("a", "2026-01-01T10:00:00Z", "palavranova"))

    assert result == ChangeResult(applied=True)
    stored = asyncio.run(repo.get("a"))
    assert stored is not None
    assert stored.modified == "2026-01-01T10:00:00+00:00"
    assert found(repo, "palavranova") == ["a"]


def test_the_documents_own_modified_value_is_kept_verbatim(
    repo: SqliteSearchRepository,
) -> None:
    apply(repo, upsert("a", "2026-01-01T10:00:00Z", modified="2026-01-01T10:00:00Z"))

    stored = asyncio.run(repo.get("a"))
    assert stored is not None and stored.modified == "2026-01-01T10:00:00Z"


def test_newer_update_replaces_the_projection_and_its_search_text(
    repo: SqliteSearchRepository,
) -> None:
    apply(repo, upsert("a", "2026-01-01T10:00:00Z", "palavraantiga"))

    result = apply(repo, upsert("a", "2026-01-02T10:00:00Z", "palavranova"))

    assert result.applied is True
    assert content_of(repo, "a") == "palavranova"
    assert found(repo, "palavraantiga") == []
    assert found(repo, "palavranova") == ["a"]


def test_redelivering_the_same_event_does_not_change_the_index(
    repo: SqliteSearchRepository,
) -> None:
    event = upsert("a", "2026-01-01T10:00:00Z", "palavraunica")

    first = apply(repo, event)
    before = asyncio.run(repo.get("a"))
    second = apply(repo, event)
    third = apply(repo, event)

    assert first.applied is True
    assert second == third == ChangeResult(applied=False, reason="stale_version")
    assert asyncio.run(repo.get("a")) == before
    assert found(repo, "palavraunica") == ["a"]


def test_an_older_update_arriving_late_is_ignored(
    repo: SqliteSearchRepository,
) -> None:
    apply(repo, upsert("a", "2026-01-03T10:00:00Z", "versao3"))

    result = apply(repo, upsert("a", "2026-01-02T10:00:00Z", "versao2"))

    assert result == ChangeResult(applied=False, reason="stale_version")
    assert content_of(repo, "a") == "versao3"


def test_events_delivered_out_of_order_converge_to_the_newest(
    repo: SqliteSearchRepository,
) -> None:
    for version, content in [
        ("2026-01-03T10:00:00Z", "versao3"),
        ("2026-01-01T10:00:00Z", "versao1"),
        ("2026-01-02T10:00:00Z", "versao2"),
    ]:
        apply(repo, upsert("a", version, content))

    assert content_of(repo, "a") == "versao3"


def test_versions_are_compared_as_instants_across_time_zones(
    repo: SqliteSearchRepository,
) -> None:
    apply(repo, upsert("a", "2026-01-01T11:00:00Z", "utc11"))

    # 12:00+02:00 is 10:00 UTC: older than the stored 11:00 UTC.
    older = apply(repo, upsert("a", "2026-01-01T12:00:00+02:00", "mais antigo"))
    # 14:00+02:00 is 12:00 UTC: newer.
    newer = apply(repo, upsert("a", "2026-01-01T14:00:00+02:00", "mais novo"))

    assert older.applied is False and newer.applied is True
    assert content_of(repo, "a") == "mais novo"


def test_a_version_without_an_offset_is_read_as_utc(
    repo: SqliteSearchRepository,
) -> None:
    apply(repo, upsert("a", "2026-01-01T10:00:00", "naive"))

    assert apply(repo, upsert("a", "2026-01-01T10:00:00Z", "mesmo")).applied is False
    assert apply(repo, upsert("a", "2026-01-01T10:00:01Z", "depois")).applied is True


def test_delete_removes_the_projection_and_leaves_a_tombstone(
    repo: SqliteSearchRepository,
) -> None:
    apply(repo, upsert("a", "2026-01-01T10:00:00Z", "palavraremovida"))

    result = apply(repo, delete("a", "2026-01-02T10:00:00Z"))

    assert result.applied is True
    assert asyncio.run(repo.get("a")) is None
    assert found(repo, "palavraremovida") == []
    assert tombstones(repo) == {"a": "2026-01-02T10:00:00+00:00"}


def test_redelivering_a_delete_is_idempotent(repo: SqliteSearchRepository) -> None:
    apply(repo, upsert("a", "2026-01-01T10:00:00Z"))
    event = delete("a", "2026-01-02T10:00:00Z")

    first = apply(repo, event)
    second = apply(repo, event)

    assert first.applied is True
    assert second == ChangeResult(applied=False, reason="stale_version")
    assert asyncio.run(repo.get("a")) is None
    assert tombstones(repo) == {"a": "2026-01-02T10:00:00+00:00"}


def test_a_stale_update_after_a_delete_does_not_resurrect_the_document(
    repo: SqliteSearchRepository,
) -> None:
    apply(repo, upsert("a", "2026-01-01T10:00:00Z"))
    apply(repo, delete("a", "2026-01-03T10:00:00Z"))

    late = apply(repo, upsert("a", "2026-01-02T10:00:00Z", "fantasma"))

    assert late == ChangeResult(applied=False, reason="stale_version")
    assert asyncio.run(repo.get("a")) is None
    assert found(repo, "fantasma") == []


def test_an_update_with_the_deleted_version_is_ignored(
    repo: SqliteSearchRepository,
) -> None:
    apply(repo, delete("a", "2026-01-03T10:00:00Z"))

    assert apply(repo, upsert("a", "2026-01-03T10:00:00Z")).applied is False


def test_a_newer_update_recreates_a_deleted_document_and_clears_the_tombstone(
    repo: SqliteSearchRepository,
) -> None:
    apply(repo, upsert("a", "2026-01-01T10:00:00Z"))
    apply(repo, delete("a", "2026-01-02T10:00:00Z"))

    result = apply(repo, upsert("a", "2026-01-03T10:00:00Z", "ressuscitado"))

    assert result.applied is True
    assert content_of(repo, "a") == "ressuscitado"
    assert tombstones(repo) == {}


def test_delete_of_an_unknown_document_records_a_tombstone(
    repo: SqliteSearchRepository,
) -> None:
    assert apply(repo, delete("ghost", "2026-01-02T10:00:00Z")).applied is True
    assert tombstones(repo) == {"ghost": "2026-01-02T10:00:00+00:00"}

    # The create that was overtaken by the delete is rejected afterwards.
    assert apply(repo, upsert("ghost", "2026-01-01T10:00:00Z")).applied is False
    assert asyncio.run(repo.get("ghost")) is None


def test_a_delete_older_than_the_projection_is_ignored(
    repo: SqliteSearchRepository,
) -> None:
    apply(repo, upsert("a", "2026-01-03T10:00:00Z", "vivo"))

    result = apply(repo, delete("a", "2026-01-02T10:00:00Z"))

    assert result == ChangeResult(applied=False, reason="stale_version")
    assert content_of(repo, "a") == "vivo"
    assert tombstones(repo) == {}


def test_a_delete_at_the_projections_version_applies(
    repo: SqliteSearchRepository,
) -> None:
    apply(repo, upsert("a", "2026-01-03T10:00:00Z"))

    assert apply(repo, delete("a", "2026-01-03T10:00:00Z")).applied is True
    assert asyncio.run(repo.get("a")) is None


def test_a_projection_without_a_known_version_accepts_any_event(
    repo: SqliteSearchRepository,
) -> None:
    asyncio.run(
        repo.index(SearchDocument(document_id="old", title="Velho", content="legado"))
    )

    result = apply(repo, upsert("old", "2020-01-01T00:00:00Z", "atualizado"))

    assert result.applied is True
    assert content_of(repo, "old") == "atualizado"


def test_backfill_upserts_clear_a_tombstone(repo: SqliteSearchRepository) -> None:
    apply(repo, delete("a", "2026-01-02T10:00:00Z"))
    assert "a" in tombstones(repo)

    asyncio.run(
        repo.index(SearchDocument(document_id="a", title="Volta", content="backfill"))
    )

    assert tombstones(repo) == {}
    assert content_of(repo, "a") == "backfill"


def test_rollback_delete_leaves_no_tombstone_and_allows_a_reindex(
    repo: SqliteSearchRepository,
) -> None:
    apply(repo, upsert("a", "2026-01-05T10:00:00Z"))

    assert asyncio.run(repo.delete("a")) is True

    assert tombstones(repo) == {}
    # With no tombstone and no projection, even an old version indexes again.
    assert apply(repo, upsert("a", "2026-01-01T10:00:00Z", "refeito")).applied is True


def test_an_upsert_event_without_a_document_is_a_programming_error(
    repo: SqliteSearchRepository,
) -> None:
    event = ChangeEvent(kind="upsert", document_id="a", version=at("2026-01-01"))

    with pytest.raises(ValueError):
        apply(repo, event)
    assert asyncio.run(repo.get("a")) is None
