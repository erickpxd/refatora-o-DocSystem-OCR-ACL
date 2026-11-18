"""Repositório persistente do Search Service baseado em SQLite."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from search_service.domain.models import SearchDocument
from search_service.domain.models import SearchHit
from search_service.domain.models import SearchIndexRepository
from search_service.domain.models import TagRef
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

    async def get(self, document_id: str) -> SearchDocument | None:
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT {INDEX_COLUMNS} FROM search_documents WHERE document_id = ?",
                (document_id,),
            ).fetchone()
        return _row_to_document(row) if row is not None else None

    async def search(self, query: str, limit: int = 10) -> list[SearchHit]:
        terms = [t.lower() for t in re.findall(r"\w+", query)]
        if not terms:
            return []

        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT {INDEX_COLUMNS} FROM search_documents"
            ).fetchall()

        hits: list[SearchHit] = []
        for row in rows:
            doc = _row_to_document(row)
            full = " ".join(
                [
                    doc.title,
                    doc.content,
                    *doc.tag_names,
                    doc.correspondent or "",
                    doc.document_type or "",
                ]
            ).lower()
            matches = sum(full.count(t) for t in terms)
            if matches > 0:
                content_lower = doc.content.lower()
                positions = [content_lower.find(term) for term in terms]
                positions = [position for position in positions if position >= 0]
                position = min(positions) if positions else 0
                start = max(0, position - 30)
                end = min(len(doc.content), position + 100)
                snippet = doc.content[start:end].replace("\n", " ")
                hits.append(
                    SearchHit(
                        document_id=doc.document_id,
                        title=doc.title,
                        score=float(matches),
                        snippet=snippet,
                    )
                )

        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:limit]

    async def delete(self, document_id: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM search_documents WHERE document_id = ?",
                (document_id,),
            )
            return cursor.rowcount == 1

    async def ping(self) -> bool:
        try:
            with self._connect() as connection:
                return connection.execute("SELECT 1").fetchone()[0] == 1
        except sqlite3.Error:
            return False
