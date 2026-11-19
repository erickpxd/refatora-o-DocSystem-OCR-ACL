"""Repositório persistente do Search Service baseado em SQLite."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from search_service.domain.models import SearchDocument
from search_service.domain.models import SearchFilters
from search_service.domain.models import SearchHit
from search_service.domain.models import SearchIndexRepository
from search_service.domain.models import SearchPage
from search_service.domain.models import TagRef
from search_service.infrastructure.migrations import FTS_TABLE
from search_service.infrastructure.migrations import run_migrations

INDEX_COLUMNS = (
    "document_id, title, content, tags_json, correspondent, document_type, "
    "created, added, modified, owner_id"
)


def _load_tags(raw: str) -> list[TagRef]:
    """Reads stored tags in either the structured or the legacy string shape."""
    try:
        stored = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return []
    tags: list[TagRef] = []
    for tag in stored if isinstance(stored, list) else []:
        if isinstance(tag, dict):
            name = tag.get("name")
            tags.append(
                TagRef(
                    id=tag.get("id"),
                    name="" if name is None else str(name),
                )
            )
        else:
            tags.append(TagRef(name=str(tag)))
    return tags


def _row_to_document(row: sqlite3.Row) -> SearchDocument:
    return SearchDocument(
        document_id=row["document_id"],
        title=row["title"],
        content=row["content"],
        tags=_load_tags(row["tags_json"]),
        correspondent=row["correspondent"],
        document_type=row["document_type"],
        created=row["created"],
        added=row["added"],
        modified=row["modified"],
        owner_id=row["owner_id"],
    )


def _searchable_text(doc: SearchDocument, title_only: bool) -> str:
    """Text considered by the free-text query (title scoping when asked)."""
    if title_only:
        return doc.title.lower()
    return " ".join(
        [
            doc.title,
            doc.content,
            *doc.tag_names,
            doc.correspondent or "",
            doc.document_type or "",
        ]
    ).lower()


def _snippet(doc: SearchDocument, terms: list[str], title_only: bool) -> str:
    """Window around the first term found in content, or the title itself."""
    if title_only:
        return doc.title
    content_lower = doc.content.lower()
    positions = [content_lower.find(term) for term in terms]
    positions = [position for position in positions if position >= 0]
    position = min(positions) if positions else 0
    start = max(0, position - 30)
    end = min(len(doc.content), position + 100)
    return doc.content[start:end].replace("\n", " ")


def _tag_matches(doc: SearchDocument, value: str) -> bool:
    """A tag value matches by id (numeric) or by name, case-insensitive."""
    needle = value.strip()
    if not needle:
        return False
    if needle.isdigit():
        identifier = int(needle)
        if any(tag.id == identifier for tag in doc.tags):
            return True
    return any(tag.name.casefold() == needle.casefold() for tag in doc.tags)


def _matches_filters(doc: SearchDocument, filters: SearchFilters) -> bool:
    """AND semantics: every present filter must accept the document."""
    if filters.tags:
        if filters.tags_match == "any":
            if not any(_tag_matches(doc, tag) for tag in filters.tags):
                return False
        elif not all(_tag_matches(doc, tag) for tag in filters.tags):
            return False
    if filters.correspondent is not None:
        stored = (doc.correspondent or "").casefold()
        if stored != filters.correspondent.casefold():
            return False
    if filters.document_type is not None:
        stored = (doc.document_type or "").casefold()
        if stored != filters.document_type.casefold():
            return False
    if filters.created_after is not None or filters.created_before is not None:
        created = (doc.created or "")[:10]
        if not created:
            return False
        if (
            filters.created_after is not None
            and created < filters.created_after.isoformat()
        ):
            return False
        if (
            filters.created_before is not None
            and created > filters.created_before.isoformat()
        ):
            return False
    return True


def _to_hit(doc: SearchDocument, score: float, snippet: str) -> SearchHit:
    return SearchHit(
        document_id=doc.document_id,
        title=doc.title,
        score=score,
        snippet=snippet,
        tags=list(doc.tags),
        correspondent=doc.correspondent,
        document_type=doc.document_type,
        created=doc.created,
        added=doc.added,
        modified=doc.modified,
        owner_id=doc.owner_id,
    )


class SqliteSearchRepository(SearchIndexRepository):
    """Índice simples, persistente e independente do banco do legado.

    SQLite é suficiente para a PoC e mantém o limite arquitetural: o serviço não
    lê tabelas internas do Paperless. Uma evolução para Tantivy/OpenSearch pode
    implementar a mesma porta ``SearchIndexRepository``.
    """

    def __init__(self, database_path: str) -> None:
        self._database_path = database_path
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._database_path, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            run_migrations(connection)
        finally:
            connection.close()

    async def index(self, doc: SearchDocument) -> None:
        values = (
            doc.document_id,
            doc.title,
            doc.content,
            json.dumps(
                [{"id": tag.id, "name": tag.name} for tag in doc.tags],
                ensure_ascii=False,
            ),
            doc.correspondent,
            doc.document_type,
            doc.created,
            doc.added,
            doc.modified,
            doc.owner_id,
        )
        with self._connect() as connection:
            connection.execute(
                f"""
                INSERT INTO search_documents ({INDEX_COLUMNS})
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(document_id) DO UPDATE SET
                    title = excluded.title,
                    content = excluded.content,
                    tags_json = excluded.tags_json,
                    correspondent = excluded.correspondent,
                    document_type = excluded.document_type,
                    created = excluded.created,
                    added = excluded.added,
                    modified = excluded.modified,
                    owner_id = excluded.owner_id,
                    updated_at = CURRENT_TIMESTAMP
                """,
                values,
            )
            rowid = connection.execute(
                "SELECT rowid FROM search_documents WHERE document_id = ?",
                (doc.document_id,),
            ).fetchone()[0]
            connection.execute(f"DELETE FROM {FTS_TABLE} WHERE rowid = ?", (rowid,))
            connection.execute(
                f"INSERT INTO {FTS_TABLE} "
                "(rowid, title, content, tags, correspondent, document_type) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    rowid,
                    doc.title,
                    doc.content,
                    " ".join(doc.tag_names),
                    doc.correspondent or "",
                    doc.document_type or "",
                ),
            )

    async def get(self, document_id: str) -> SearchDocument | None:
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT {INDEX_COLUMNS} FROM search_documents WHERE document_id = ?",
                (document_id,),
            ).fetchone()
        return _row_to_document(row) if row is not None else None

    async def search(
        self,
        query: str,
        limit: int = 10,
        filters: SearchFilters | None = None,
        offset: int = 0,
    ) -> SearchPage:
        terms = [t.lower() for t in re.findall(r"\w+", query)]
        if not terms:
            return SearchPage(total=0)
        active_filters = filters or SearchFilters()

        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT {INDEX_COLUMNS} FROM search_documents"
            ).fetchall()

        hits: list[SearchHit] = []
        for row in rows:
            doc = _row_to_document(row)
            if not _matches_filters(doc, active_filters):
                continue
            haystack = _searchable_text(doc, active_filters.title_only)
            matches = sum(haystack.count(t) for t in terms)
            if matches > 0:
                hits.append(
                    _to_hit(
                        doc,
                        float(matches),
                        _snippet(doc, terms, active_filters.title_only),
                    )
                )

        # Score desc, then document_id asc: a total order, so equal scores
        # never swap places between requests and pages stay consistent.
        hits.sort(key=lambda h: (-h.score, h.document_id))
        return SearchPage(total=len(hits), hits=hits[offset : offset + limit])

    async def delete(self, document_id: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT rowid FROM search_documents WHERE document_id = ?",
                (document_id,),
            ).fetchone()
            if row is None:
                return False
            connection.execute(f"DELETE FROM {FTS_TABLE} WHERE rowid = ?", (row[0],))
            connection.execute(
                "DELETE FROM search_documents WHERE document_id = ?",
                (document_id,),
            )
            return True

    async def ping(self) -> bool:
        try:
            with self._connect() as connection:
                return connection.execute("SELECT 1").fetchone()[0] == 1
        except sqlite3.Error:
            return False
