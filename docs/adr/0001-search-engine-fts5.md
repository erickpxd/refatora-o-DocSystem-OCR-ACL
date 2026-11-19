# ADR 0001: SQLite FTS5 as the search engine

- Status: accepted
- Context issue: improve relevance scoring and highlighting

## Context

Ranking was `str.count()` over every row (a full table scan, summing raw term
occurrences), and snippets were a plain window around the first hit with no
field awareness. Rare terms could not outrank common ones, there was no length
normalization and the UI had nothing to render match context with.

Constraints from the capstone:

- 12-factor: configuration through the environment, the index is a backing
  resource attached by path (`SEARCH_DATABASE_PATH`), the process stays
  stateless and disposable.
- Simple Compose deploy: one container for this service, one volume for its
  database. No extra service to provision, secure, size or monitor.
- The service must not read Paperless internals and must keep the
  `SearchIndexRepository` port so the engine stays replaceable.

## Options

| Option | Ranking | Ops cost | Verdict |
| --- | --- | --- | --- |
| Keep `LIKE`/`count` | none beyond raw frequency, full scan | none | does not meet the goal |
| SQLite FTS5 | BM25 with per-column weights, inverted index, prefix queries | none: ships with SQLite already used here | chosen |
| External engine (OpenSearch, Meilisearch, Tantivy server) | best | extra container, memory, auth, volume, backups, health checks | disproportionate for the capstone |

## Decision

Use SQLite FTS5 inside the existing database file.

- A standalone `search_fts` virtual table (`title`, `content`, `tags`,
  `correspondent`, `document_type`) is keyed by the `rowid` of
  `search_documents` and maintained by the repository in the same transaction
  as every index and delete.
- Tokenizer `unicode61 remove_diacritics 2`: case- and accent-insensitive, so
  `Indústria` matches `industria`.
- Ranking is `bm25()` with column weights (title 10, tags 5, correspondent 3,
  document type 3, content 1). The reported `score` is `-bm25`, so higher is
  better and always positive for a match.
- Terms are OR-ed, as before; BM25 puts documents that match more terms, and
  rarer terms, first. Ties break by `document_id` for stable pagination.
- Highlighting is computed from the same normalized terms in Python, so offsets
  stay in the original text, and HTML is escaped before `<em>` is added.
- The `SearchIndexRepository` port is unchanged; only the SQLite adapter knows
  about FTS5. A future Tantivy or OpenSearch adapter implements the same port.

## Consequences

- Matching changes from arbitrary substring to token **prefix** matching:
  `fatur` matches `fatura`, but `tura` no longer matches `fatura`. This is what
  makes an inverted index possible and is the usual search UX.
- FTS5 must be compiled into SQLite. It is in the Python 3.12 Debian image used
  by the Dockerfile; migration 3 fails fast with a clear error otherwise.
- The index stores a second copy of the searchable text. Acceptable at the
  PoC scale; the FTS table is derived and can be rebuilt by re-running
  migration 3.
- Structured filters (tags, correspondent, type, dates) still run on the
  candidate set in Python. Pushing them into SQL is a possible follow-up if the
  corpus grows.
