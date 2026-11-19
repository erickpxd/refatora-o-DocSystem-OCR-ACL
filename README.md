# Search Service

Fundação independente da fase 2. A API autentica indexação e consulta com
Bearer token e persiste documentos em um banco SQLite pertencente ao serviço.
O contrato de repositório permite trocar o mecanismo sem acoplar casos de uso.

- `POST /api/v1/search/index`
- `DELETE /api/v1/search/index/{document_id}` (remove a projeção durante rollback)
- `GET /api/v1/search/query?q=...`
- Swagger UI: `/docs`
- OpenAPI: `/openapi.json`
- Saúde e storage: `/health`

## Index schema

`POST /api/v1/search/index` stores the Paperless fields the monolith needs for
equivalent queries and permission filtering: `correspondent`, `document_type`,
`created`, `added`, `modified` (source version marker), `owner_id` and
structured tags (`{"id": 12, "name": "fiscal"}`; plain strings are still
accepted and normalized). All of them are optional.

The schema is versioned: pending migrations run on startup and are recorded in
`schema_migrations`, so they are idempotent, safe to re-run and upgrade
existing rows without data loss. The field-by-field backfill mapping lives in
[`docs/backfill-mapping.md`](docs/backfill-mapping.md).

## Query contract

`GET /api/v1/search/query` accepts the free-text `q` plus optional filters.
Every parameter, default and enum is declared in `openapi.yaml` and pinned by
the contract tests in `tests/test_openapi_contract.py`.

| Parameter | Default | Meaning |
| --- | --- | --- |
| `q` (required) | — | free-text terms; case-insensitive substrings over title, content, tag names, correspondent and document type (title only when `title_only=true`) |
| `limit` | `10` | maximum number of results, `1..100` |
| `offset` | `0` | number of ranked matches to skip before the page starts, `>= 0` |
| `tags` | none | repeatable and/or comma-separated; each value matches a tag by id (numeric) or by name (case-insensitive) |
| `tags_match` | `all` | enum `all` \| `any`: how several tag values combine (monolith `tags__id__all` / `tags__id__in`) |
| `correspondent` | none | case-insensitive exact match on the indexed correspondent name |
| `document_type` | none | case-insensitive exact match on the indexed document type name |
| `created_after` | none | inclusive lower bound `YYYY-MM-DD`, like the monolith `created__date__gte` |
| `created_before` | none | inclusive upper bound `YYYY-MM-DD`, like the monolith `created__date__lte` |
| `title_only` | `false` | restricts the free-text match to the title (monolith title search mode) |

**AND semantics**: a document is returned only when the text query matches it
*and* every supplied filter accepts it — filters narrow the text result set,
they never widen it. A `NULL` metadata field never satisfies a filter on that
field, and any date filter excludes documents without a `created` date.

Each result echoes the filterable metadata (`tags` as id + name,
`correspondent`, `document_type`, `created`, `added`, `modified`, `owner_id`)
beside `document_id`, `title`, `score` and `snippet`, so a monolith-like list
can be rendered from a single response.

### Pagination and `total`

Results are ordered by `score` descending, then `document_id` ascending
(string order). Ties are always broken the same way, so walking the pages with
`offset = 0, limit, 2 * limit, ...` returns every match exactly once, with no
duplicated or skipped rows, as long as the index does not change in between.

The response envelope is `{"total", "limit", "offset", "results"}`:

- `total` is the number of documents matching the query and filters, independent
  of `limit` and `offset` — use it for "N results" and for the page count
  (`ceil(total / limit)`).
- `limit` and `offset` echo the values applied to this page.
- An `offset` at or beyond `total` is not an error: it returns an empty
  `results` list with the same `total`. A negative or non-integer `offset` is
  rejected with `422`.

```bash
curl -H "Authorization: Bearer $SEARCH_SERVICE_TOKEN" \
  "http://localhost:8002/api/v1/search/query?q=contrato&tags=fiscal&tags_match=all&correspondent=Globex&created_after=2026-01-01&created_before=2026-12-31&title_only=false&limit=10&offset=0"
```

## Execução independente

```bash
docker build -t paperless-search-service:local .
docker run --rm -p 8002:8002 \
  -e SEARCH_SERVICE_TOKEN=change-me-local \
  -v paperless-search-data:/data \
  paperless-search-service:local
```

Execute `make test` para validar autenticação, OpenAPI e persistência no Python
3.12. A integração da SPA/Gateway do Paperless com esses endpoints ainda
pertence à fase 2 e fica no repositório `capstone-paperless-ngx`.

## Laboratório 7 — idempotência e rollback

A atividade em grupo usa `document_id` como chave idempotente de upsert e o
endpoint `DELETE /api/v1/search/index/{document_id}` para reversão controlada
de projeções. A remoção retorna 204 sem corpo; uma repetição retorna 404 e não
afeta documentos, OCR ou metadados autoritativos do Paperless.
