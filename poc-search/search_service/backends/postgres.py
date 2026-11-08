"""Adapter PostgreSQL + pgvector (FTS nativo `tsvector` + `pg_trgm` + vetor HNSW)."""
from typing import Optional

import psycopg
from psycopg.rows import dict_row

from .. import config
from .base import SearchBackend, SearchQuery

DDL = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS unaccent;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_ts_config WHERE cfgname = 'pt_unaccent') THEN
    CREATE TEXT SEARCH CONFIGURATION pt_unaccent (COPY = portuguese);
    ALTER TEXT SEARCH CONFIGURATION pt_unaccent
      ALTER MAPPING FOR hword, hword_part, word WITH unaccent, portuguese_stem;
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS search_documents (
  id             bigint PRIMARY KEY,
  title          text NOT NULL,
  content        text NOT NULL,
  correspondent  text,
  document_type  text,
  tags           text[] NOT NULL DEFAULT '{{}}',
  created        date,
  owner_id       int,
  viewer_ids     int[] NOT NULL DEFAULT '{{}}',
  version        bigint NOT NULL,
  deleted        boolean NOT NULL DEFAULT false,
  search_extra   text,  -- correspondente + tags (texto), preenchido pela aplicação
  tsv tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('pt_unaccent', title), 'A') ||
        setweight(to_tsvector('pt_unaccent', coalesce(search_extra, '')), 'B') ||
        setweight(to_tsvector('pt_unaccent', content), 'C')) STORED,
  embedding      vector({config.EMBEDDING_DIMS}),
  indexed_at     timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_sd_tsv     ON search_documents USING gin (tsv);
CREATE INDEX IF NOT EXISTS ix_sd_tags    ON search_documents USING gin (tags);
CREATE INDEX IF NOT EXISTS ix_sd_title   ON search_documents USING gin (lower(title) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_sd_created ON search_documents (created);
CREATE INDEX IF NOT EXISTS ix_sd_emb     ON search_documents USING hnsw (embedding vector_cosine_ops);
"""

UPSERT = """
INSERT INTO search_documents AS s
  (id, title, content, correspondent, document_type, tags, created, owner_id, viewer_ids,
   version, deleted, search_extra, embedding, indexed_at)
VALUES (%(id)s, %(title)s, %(content)s, %(correspondent)s, %(document_type)s, %(tags)s, %(created)s,
        %(owner_id)s, %(viewer_ids)s, %(version)s, %(deleted)s, %(search_extra)s, %(embedding)s::vector, now())
ON CONFLICT (id) DO UPDATE SET
  title = EXCLUDED.title, content = EXCLUDED.content, correspondent = EXCLUDED.correspondent,
  document_type = EXCLUDED.document_type, tags = EXCLUDED.tags, created = EXCLUDED.created,
  owner_id = EXCLUDED.owner_id, viewer_ids = EXCLUDED.viewer_ids, version = EXCLUDED.version,
  deleted = EXCLUDED.deleted, search_extra = EXCLUDED.search_extra, embedding = EXCLUDED.embedding,
  indexed_at = now()
WHERE s.version < EXCLUDED.version   -- descarta eventos duplicados/atrasados (idempotência)
RETURNING id
"""

COLS = "id, title, correspondent, document_type, tags, to_char(created,'YYYY-MM-DD') AS created, version"


def _vec(v: list) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


class PostgresBackend(SearchBackend):
    name = "postgres"

    def __init__(self, dsn: str = config.PG_DSN):
        self.conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)

    def setup(self, reset: bool = False) -> None:
        with self.conn.cursor() as cur:
            if reset:
                cur.execute("DROP TABLE IF EXISTS search_documents")
            cur.execute(DDL)

    def refresh(self) -> None:
        pass  # visibilidade imediata após o COMMIT (leitura consistente no primário)

    def upsert(self, docs: list) -> dict:
        applied = 0
        with self.conn.cursor() as cur:
            for d in docs:
                row = {k: d.get(k) for k in ("id", "title", "content", "correspondent", "document_type",
                                             "created", "owner_id", "version")}
                row.update(tags=d.get("tags") or [], viewer_ids=d.get("viewer_ids") or [],
                           deleted=bool(d.get("deleted", False)),
                           search_extra=f"{d.get('correspondent') or ''} {' '.join(d.get('tags') or [])}",
                           embedding=_vec(d["embedding"]))
                cur.execute(UPSERT, row)
                applied += 1 if cur.fetchone() else 0
        return {"applied": applied, "stale": len(docs) - applied}

    def purge(self, ids: list) -> None:
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM search_documents WHERE id = ANY(%s)", (ids,))

    @staticmethod
    def _where(q: SearchQuery) -> tuple:
        clauses, params = ["NOT deleted"], {}
        if q.tags:
            clauses.append("tags @> %(tags)s::text[]")
            params["tags"] = q.tags
        if q.correspondent:
            clauses.append("lower(correspondent) = lower(%(corr)s)")
            params["corr"] = q.correspondent
        if q.document_type:
            clauses.append("lower(document_type) = lower(%(dtype)s)")
            params["dtype"] = q.document_type
        if q.created_from:
            clauses.append("created >= %(cfrom)s")
            params["cfrom"] = q.created_from
        if q.created_to:
            clauses.append("created <= %(cto)s")
            params["cto"] = q.created_to
        if q.user_id is not None:
            clauses.append("(owner_id = %(uid)s OR %(uid)s = ANY(viewer_ids))")
            params["uid"] = q.user_id
        return " AND ".join(clauses), params

    def fulltext(self, query: SearchQuery, limit: int, offset: int) -> tuple:
        where, params = self._where(query)
        params.update(limit=limit, offset=offset)
        if query.q:
            params["q"] = query.q
            sql = f"""
              SELECT {COLS}, ts_rank_cd(tsv, tq, 32) AS score,
                     ts_headline('pt_unaccent', content, tq,
                                 'StartSel=<em>,StopSel=</em>,MaxFragments=1,MaxWords=20,MinWords=8') AS highlight,
                     count(*) OVER() AS total
              FROM search_documents, websearch_to_tsquery('pt_unaccent', %(q)s) tq
              WHERE tsv @@ tq AND {where}
              ORDER BY score DESC, id LIMIT %(limit)s OFFSET %(offset)s"""
        else:
            sql = f"""SELECT {COLS}, 0::float AS score, NULL AS highlight, count(*) OVER() AS total
                      FROM search_documents WHERE {where}
                      ORDER BY created DESC LIMIT %(limit)s OFFSET %(offset)s"""
        with self.conn.cursor() as cur:
            rows = cur.execute(sql, params).fetchall()
        total = rows[0]["total"] if rows else 0
        for r in rows:
            r.pop("total")
            r["score"] = round(float(r["score"]), 4)
        return total, rows

    def semantic(self, query: SearchQuery, vector: list, k: int) -> list:
        where, params = self._where(query)
        params.update(v=_vec(vector), k=k)
        sql = f"""SELECT {COLS}, 1 - (embedding <=> %(v)s::vector) AS score, NULL AS highlight
                  FROM search_documents WHERE {where}
                  ORDER BY embedding <=> %(v)s::vector LIMIT %(k)s"""
        with self.conn.cursor() as cur:
            rows = cur.execute(sql, params).fetchall()
        for r in rows:
            r["score"] = round(float(r["score"]), 4)
        return rows

    def suggest(self, prefix: str, user_id: Optional[int], limit: int) -> list:
        where, params = self._where(SearchQuery(user_id=user_id))
        params.update(p=prefix.lower(), like=f"%{prefix.lower()}%", limit=limit)
        sql = f"""SELECT DISTINCT ON (title) id, title,
                         word_similarity(%(p)s, lower(title)) + (lower(title) LIKE %(p)s || '%%')::int AS score
                  FROM search_documents
                  WHERE {where} AND (lower(title) LIKE %(like)s OR %(p)s <%% lower(title))
                  ORDER BY title, score DESC"""
        with self.conn.cursor() as cur:
            rows = cur.execute(sql, params).fetchall()
        rows.sort(key=lambda r: -r["score"])
        return [{"text": r["title"], "document_id": r["id"], "score": round(float(r["score"]), 4)}
                for r in rows[:limit]]

    def versions(self) -> dict:
        with self.conn.cursor() as cur:
            rows = cur.execute("SELECT id, version, deleted FROM search_documents").fetchall()
        return {r["id"]: (r["version"], r["deleted"]) for r in rows}

    def get(self, doc_id: int) -> Optional[dict]:
        with self.conn.cursor() as cur:
            return cur.execute(f"SELECT {COLS}, deleted, content FROM search_documents WHERE id=%s",
                               (doc_id,)).fetchone()

