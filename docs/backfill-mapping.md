# Backfill field mapping (Paperless → Search Service)

The monolith (`capstone-paperless-ngx`, `scripts/search_backfill.py`) is the
only writer of the projection after the initial backfill. Paperless stays the
source of truth: the script reads versioned API endpoints, maps each field to
the `POST /api/v1/search/index` payload and records every projected id in a
JSONL manifest used for scoped rollback.

## Field by field

Source: one item of `GET /api/documents/` (paginated), plus the lookup
endpoints used to resolve ids into names.

| Paperless API field | Lookup endpoint | `POST /api/v1/search/index` payload | Index column | Notes |
| --- | --- | --- | --- | --- |
| `id` (int) | — | `document_id` (string) | `document_id` (PK) | Legacy id preserved as the idempotency key for upsert/rollback |
| `title` (string) | — | `title` | `title` | Searchable |
| `content` (string) | — | `content` | `content` | OCR text, searchable; source of the result snippet |
| `tags` (list[int]) | `GET /api/tags/` | `tags: [{"id": 12, "name": "fiscal"}, ...]` | `tags_json` | Structured tags (id + name); names resolved by id |
| `correspondent` (int \| null) | `GET /api/correspondents/` | `correspondent` (name) | `correspondent` | Name, not id, so queries match what the UI shows |
| `document_type` (int \| null) | `GET /api/document_types/` | `document_type` (name) | `document_type` | Name, not id, so queries match what the UI shows |
| `created` (date) | — | `created` (`YYYY-MM-DD`) | `created` | Document date, kept verbatim |
| `added` (datetime) | — | `added` (ISO 8601) | `added` | Ingestion date, kept verbatim |
| `modified` (datetime) | — | `modified` (ISO 8601) | `modified` | Source version marker: a projection whose `modified` is older than Paperless is stale and must be re-indexed |
| `owner` (int \| null) | — | `owner_id` (int) | `owner_id` | Owner id for permission filtering; `null` means the document is public |
| — | — | — | `updated_at` | Service-managed (`CURRENT_TIMESTAMP`) on every upsert |

Not projected (out of scope, stay in Paperless only): `storage_path`,
`archive_serial_number`, `page_count`, `notes`, `original_file_name`,
`custom_fields`, `asn`, `starred`, `is_shared`.

## Payload rules

- Every expanded field is **optional**: a payload with only
  `document_id`, `title` and `content` is valid and stores `NULL`/`[]` for the
  rest, so older projections keep working.
- `tags` accepts both shapes: structured objects (sent by the current
  backfill) and plain strings (legacy payloads). Strings are normalized to
  `{"id": null, "name": "<string>"}` on write and during migration.
- Re-indexing the same `document_id` overwrites all projected fields and bumps
  `updated_at`; it never deletes the row.

## Migration and re-backfill

- The service runs pending migrations on startup. Applied versions are
  recorded in the `schema_migrations` table, so migrations are idempotent and
  safe to re-run; each runs in its own transaction together with its version
  record.
- Migration 2 adds `correspondent`, `document_type`, `created`, `added`,
  `modified` and `owner_id`, and rewrites legacy plain-string `tags_json` rows
  as structured tags without dropping names.
- Rows created before the migration keep serving searches with their original
  content; they gain `NULL` metadata until they are re-indexed.
- `POST /api/v1/search/index/bulk` accepts the same item payload as the table
  above, so the backfill can send a page of documents per request instead of
  one `POST` per document. Per-item `indexed`/`failed` results make a failed
  item retryable on its own, and re-sending a whole batch is idempotent. Record
  in the manifest only the ids reported as `indexed`.
- To refresh every projection with the expanded fields, run the backfill again
  from the monolith (`make search-backfill`): upserts are keyed by
  `document_id`, so no rollback is required and no data is lost.
- To rebuild from scratch instead: `make search-backfill-rollback` (removes
  only the ids in the manifest) followed by `make search-backfill`.

## Live sync mapping

After the backfill, the monolith keeps the projection fresh with
`POST /api/v1/search/events` (see the README, "Live sync"). The `document`
payload of created/updated events is exactly the mapping above; only the
envelope is new:

| Paperless change | Event `type` | `version` | `document` |
| --- | --- | --- | --- |
| document consumed / created | `document.created` | `modified` | full payload |
| document edited (title, content, tags, correspondent, type, owner...) | `document.updated` | `modified` | full payload |
| document deleted | `document.deleted` | deletion time (must be later than the last `modified` sent) | omitted |

Rules for the monolith side:

- `version` must grow with every change to a document; Paperless `modified`
  does. Resend with the same `version` and the event is ignored, not
  duplicated.
- Treat `applied` and `ignored` responses as success; retry only on network
  errors and `5xx`. Order of delivery does not matter.
- A tombstone left by a delete is lifted by a newer created/updated event, or by
  the backfill (`POST /index`, `POST /index/bulk`).
- Rollback (`DELETE /index/{id}`) stays a hard delete without tombstone: the
  manifest-scoped rollback keeps working, and a rolled-back document can be
  backfilled or re-sent afterwards.
- To catch up after downtime, walk `GET /api/v1/search/reconcile`, diff it
  against Paperless, and send created/updated/deleted events (or run the
  backfill) for the differences.

## Coordination with the monolith

`scripts/search_backfill.py` in `capstone-paperless-ngx` must send the payload
described above; `poc/tests/test_search_backfill.py` pins the mapping. When a
field is added here, add it to this table, to the payload builder and to that
test in the same change set.
