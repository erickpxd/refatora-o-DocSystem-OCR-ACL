"""Repositório persistente do Search Service baseado em SQLite."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from search_service.domain.models import SearchDocument
from search_service.domain.models import SearchHit
from search_service.domain.models import SearchIndexRepository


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
        with self._connect() as connection:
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

    async def index(self, doc: SearchDocument) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO search_documents (document_id, title, content, tags_json)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(document_id) DO UPDATE SET
                    title = excluded.title,
                    content = excluded.content,
                    tags_json = excluded.tags_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (doc.document_id, doc.title, doc.content, json.dumps(doc.tags)),
            )

    async def search(self, query: str, limit: int = 10) -> list[SearchHit]:
        terms = [t.lower() for t in re.findall(r"\w+", query)]
        if not terms:
            return []

        with self._connect() as connection:
            rows = connection.execute(
                "SELECT document_id, title, content, tags_json FROM search_documents"
            ).fetchall()

        hits: list[SearchHit] = []
        for row in rows:
            doc = SearchDocument(
                document_id=row["document_id"],
                title=row["title"],
                content=row["content"],
                tags=json.loads(row["tags_json"]),
            )
            full = f"{doc.title} {doc.content} {' '.join(doc.tags)}".lower()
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
