"""Repositório persistente do Search Service baseado em SQLite."""

from __future__ import annotations

import asyncio
import contextvars
import functools
import json
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from search_service.config import DEFAULT_DB_WORKERS
from search_service.domain.highlight import find_ranges
from search_service.domain.highlight import query_terms
from search_service.domain.highlight import snippet_window
from search_service.domain.models import ChangeEvent
from search_service.domain.models import ChangeResult
from search_service.domain.models import IndexOutcome
from search_service.domain.models import ProjectionPage
from search_service.domain.models import ProjectionRef
from search_service.domain.models import SearchDocument
from search_service.domain.models import SearchFilters
from search_service.domain.models import SearchHit
from search_service.domain.models import SearchIndexRepository
from search_service.domain.models import SearchPage
from search_service.domain.models import TagRef
from search_service.domain.versions import format_version
from search_service.domain.versions import parse_version
from search_service.infrastructure.migrations import FTS_TABLE
from search_service.infrastructure.migrations import TOMBSTONE_TABLE
from search_service.infrastructure.migrations import run_migrations
from search_service.tracing import traced_db

# BM25 column weights, in the column order of the ``search_fts`` table
# (title, content, tags, correspondent, document_type): a match in the title
# is worth far more than the same match in the body.
BM25_WEIGHTS = (10.0, 1.0, 5.0, 3.0, 3.0)

INDEX_COLUMNS = (
    "document_id, title, content, tags_json, correspondent, document_type, "
    "created, added, modified, owner_id"
)


def _describe_search(
    _self: object,
    query: str,
    limit: int = 10,
    filters: SearchFilters | None = None,
    offset: int = 0,
) -> dict[str, int]:
    """Span attributes of a search: sizes only, never the query text."""
    return {
        "search.query_terms": len(query_terms(query)),
        "search.limit": limit,
        "search.offset": offset,
    }


def _fts_query(terms: list[str], title_only: bool) -> str:
    """FTS5 expression: any term, as a prefix, optionally limited to the title.

    Every term is double-quoted (terms only hold letters and digits, so no
    escaping is needed) which keeps user input from being parsed as FTS syntax.
    """
    expression = " OR ".join(f'"{term}"*' for term in terms)
    return f"title : ({expression})" if title_only else expression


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


def _matched_fields(
    doc: SearchDocument, terms: list[str], title_only: bool
) -> list[str]:
    """Searchable fields containing at least one query term, in a fixed order."""
    fields = {
        "title": doc.title,
        "content": doc.content,
        "tags": " ".join(doc.tag_names),
        "correspondent": doc.correspondent or "",
        "document_type": doc.document_type or "",
    }
    if title_only:
        fields = {"title": fields["title"]}
    return [name for name, text in fields.items() if find_ranges(text, terms)]


def _to_hit(
    doc: SearchDocument, score: float, terms: list[str], title_only: bool
) -> SearchHit:
    snippet = doc.title if title_only else snippet_window(doc.content, terms)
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
        title_ranges=find_ranges(doc.title, terms),
        snippet_ranges=find_ranges(snippet, terms),
        matched_fields=_matched_fields(doc, terms, title_only),
    )


class SqliteSearchRepository(SearchIndexRepository):
    """Índice simples, persistente e independente do banco do legado.

    SQLite é suficiente para a PoC e mantém o limite arquitetural: o serviço não
    lê tabelas internas do Paperless. Uma evolução para Tantivy/OpenSearch pode
    implementar a mesma porta ``SearchIndexRepository``.
    """

    def __init__(self, database_path: str, workers: int = DEFAULT_DB_WORKERS) -> None:
        self._database_path = database_path
        # A small dedicated pool instead of the loop's default executor. The
        # work is mostly CPU-bound Python (row decoding, filtering, ranking),
        # so many threads only fight over the GIL: see docs/adr/0004.
        self._executor = ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="search-db"
        )
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    async def _run[**P, R](
        self, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs
    ) -> R:
        """Runs a blocking repository call off the event loop.

        The caller's context is copied, so the active trace span and request
        ids stay visible inside the worker thread.
        """
        context = contextvars.copy_context()
        return await asyncio.get_running_loop().run_in_executor(
            self._executor,
            functools.partial(context.run, function, *args, **kwargs),
        )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._database_path, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            # WAL lets the UI queries read while the backfill writes; the mode
            # is stored in the database file, so it is set once.
            connection.execute("PRAGMA journal_mode=WAL")
            run_migrations(connection)
        finally:
            connection.close()

    def _upsert(self, connection: sqlite3.Connection, doc: SearchDocument) -> None:
        """Writes one document and its FTS row on an open transaction."""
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
        # An authoritative upsert brings a deleted document back.
        connection.execute(
            f"DELETE FROM {TOMBSTONE_TABLE} WHERE document_id = ?", (doc.document_id,)
        )

    def _remove(self, connection: sqlite3.Connection, document_id: str) -> bool:
        """Deletes a projection and its FTS row; True if it existed."""
        row = connection.execute(
            "SELECT rowid FROM search_documents WHERE document_id = ?",
            (document_id,),
        ).fetchone()
        if row is None:
            return False
        connection.execute(f"DELETE FROM {FTS_TABLE} WHERE rowid = ?", (row[0],))
        connection.execute(
            "DELETE FROM search_documents WHERE document_id = ?", (document_id,)
        )
        return True

    @traced_db(
        "apply_change",
        lambda _self, event: {
            "search.document_id": event.document_id,
            "search.change_kind": event.kind,
        },
    )
    async def apply_change(self, event: ChangeEvent) -> ChangeResult:
        return await self._run(self._apply_change, event)

    def _apply_change(self, event: ChangeEvent) -> ChangeResult:
        """Version-gated upsert/delete in one write transaction.

        ``BEGIN IMMEDIATE`` takes the write lock before the versions are read,
        so two deliveries for the same document cannot interleave between the
        check and the write.
        """
        connection = self._connect()
        connection.isolation_level = None
        try:
            connection.execute("BEGIN IMMEDIATE")
            projection = connection.execute(
                "SELECT modified FROM search_documents WHERE document_id = ?",
                (event.document_id,),
            ).fetchone()
            tombstone = connection.execute(
                f"SELECT version FROM {TOMBSTONE_TABLE} WHERE document_id = ?",
                (event.document_id,),
            ).fetchone()
            # A projection without a usable version accepts any event.
            projection_version = (
                parse_version(projection["modified"]) if projection else None
            )
            tombstone_version = (
                parse_version(tombstone["version"]) if tombstone else None
            )

            newer_than_tombstone = (
                tombstone_version is None or event.version > tombstone_version
            )
            if event.kind == "delete":
                # A delete at the very version of the projection still applies.
                accepted = newer_than_tombstone and (
                    projection_version is None or event.version >= projection_version
                )
            else:
                accepted = newer_than_tombstone and (
                    projection_version is None or event.version > projection_version
                )
            if not accepted:
                connection.execute("ROLLBACK")
                return ChangeResult(applied=False, reason="stale_version")

            if event.kind == "delete":
                self._remove(connection, event.document_id)
                connection.execute(
                    f"""
                    INSERT INTO {TOMBSTONE_TABLE} (document_id, version)
                    VALUES (?, ?)
                    ON CONFLICT(document_id) DO UPDATE SET
                        version = excluded.version,
                        deleted_at = CURRENT_TIMESTAMP
                    """,
                    (event.document_id, format_version(event.version)),
                )
            else:
                if event.document is None:
                    raise ValueError("an upsert change needs a document")
                document = event.document
                if document.modified is None:
                    document.modified = format_version(event.version)
                self._upsert(connection, document)
            connection.execute("COMMIT")
            return ChangeResult(applied=True)
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @traced_db("index", lambda _self, doc: {"search.document_id": doc.document_id})
    async def index(self, doc: SearchDocument) -> None:
        await self._run(self._index, doc)

    def _index(self, doc: SearchDocument) -> None:
        with self._connect() as connection:
            self._upsert(connection, doc)

    @traced_db("index_many", lambda _self, docs: {"search.batch_size": len(docs)})
    async def index_many(self, docs: list[SearchDocument]) -> list[IndexOutcome]:
        return await self._run(self._index_many, docs)

    def _index_many(self, docs: list[SearchDocument]) -> list[IndexOutcome]:
        """One transaction for the batch, one savepoint per document.

        A document that fails rolls back to its own savepoint and is reported,
        while the rest of the batch is still written and committed together.
        """
        connection = self._connect()
        # Manual transaction control: the sqlite3 default would not wrap
        # SAVEPOINT statements consistently.
        connection.isolation_level = None
        outcomes: list[IndexOutcome] = []
        try:
            connection.execute("BEGIN")
            for doc in docs:
                connection.execute("SAVEPOINT bulk_item")
                try:
                    self._upsert(connection, doc)
                except sqlite3.Error:
                    connection.execute("ROLLBACK TO bulk_item")
                    outcomes.append(
                        IndexOutcome(doc.document_id, error="storage error")
                    )
                else:
                    outcomes.append(IndexOutcome(doc.document_id))
                finally:
                    connection.execute("RELEASE bulk_item")
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        return outcomes

    @traced_db("get", lambda _self, document_id: {"search.document_id": document_id})
    async def get(self, document_id: str) -> SearchDocument | None:
        return await self._run(self._get, document_id)

    def _get(self, document_id: str) -> SearchDocument | None:
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT {INDEX_COLUMNS} FROM search_documents WHERE document_id = ?",
                (document_id,),
            ).fetchone()
        return _row_to_document(row) if row is not None else None

    @traced_db("search", _describe_search)
    async def search(
        self,
        query: str,
        limit: int = 10,
        filters: SearchFilters | None = None,
        offset: int = 0,
    ) -> SearchPage:
        return await self._run(self._search, query, limit, filters, offset)

    def _search(
        self,
        query: str,
        limit: int,
        filters: SearchFilters | None,
        offset: int,
    ) -> SearchPage:
        terms = query_terms(query)
        if not terms:
            return SearchPage(total=0)
        active_filters = filters or SearchFilters()

        columns = ", ".join(f"d.{name.strip()}" for name in INDEX_COLUMNS.split(","))
        weights = ", ".join(str(weight) for weight in BM25_WEIGHTS)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT {columns}, -bm25({FTS_TABLE}, {weights}) AS score
                FROM {FTS_TABLE}
                JOIN search_documents AS d ON d.rowid = {FTS_TABLE}.rowid
                WHERE {FTS_TABLE} MATCH ?
                """,
                (_fts_query(terms, active_filters.title_only),),
            ).fetchall()

        matches: list[tuple[SearchDocument, float]] = []
        for row in rows:
            doc = _row_to_document(row)
            if _matches_filters(doc, active_filters):
                matches.append((doc, float(row["score"])))

        # Score desc, then document_id asc: a total order, so equal scores
        # never swap places between requests and pages stay consistent.
        matches.sort(key=lambda match: (-match[1], match[0].document_id))
        page = matches[offset : offset + limit]
        return SearchPage(
            total=len(matches),
            hits=[
                _to_hit(doc, score, terms, active_filters.title_only)
                for doc, score in page
            ],
        )

    @traced_db(
        "list_projections",
        lambda _self, after, limit, include_deleted=True: {
            "search.limit": limit,
            "search.paged": after is not None,
        },
    )
    async def list_projections(
        self, after: str | None, limit: int, include_deleted: bool = True
    ) -> ProjectionPage:
        return await self._run(self._list_projections, after, limit, include_deleted)

    def _list_projections(
        self, after: str | None, limit: int, include_deleted: bool
    ) -> ProjectionPage:
        cursor = after or ""
        selects = [
            "SELECT document_id, modified AS version, updated_at, 0 AS deleted "
            "FROM search_documents WHERE document_id > :after"
        ]
        if include_deleted:
            selects.append(
                f"SELECT document_id, version, deleted_at, 1 "
                f"FROM {TOMBSTONE_TABLE} WHERE document_id > :after"
            )
        with self._connect() as connection:
            rows = connection.execute(
                " UNION ALL ".join(selects) + " ORDER BY document_id LIMIT :fetch",
                {"after": cursor, "fetch": limit + 1},
            ).fetchall()
        page = rows[:limit]
        return ProjectionPage(
            items=[
                ProjectionRef(
                    document_id=row["document_id"],
                    version=row["version"],
                    # SQLite stores "YYYY-MM-DD HH:MM:SS" in UTC.
                    updated_at=row[2].replace(" ", "T") + "Z",
                    deleted=bool(row[3]),
                )
                for row in page
            ],
            next_after=page[-1]["document_id"] if len(rows) > limit else None,
        )

    @traced_db("delete", lambda _self, document_id: {"search.document_id": document_id})
    async def delete(self, document_id: str) -> bool:
        return await self._run(self._delete, document_id)

    def _delete(self, document_id: str) -> bool:
        with self._connect() as connection:
            return self._remove(connection, document_id)

    async def ping(self) -> bool:
        return await self._run(self._ping)

    def _ping(self) -> bool:
        try:
            with self._connect() as connection:
                return bool(connection.execute("SELECT 1").fetchone()[0] == 1)
        except sqlite3.Error:
            return False
