# ADR 0002: Live sync through a versioned change receiver, with reconcile as the repair path

- Status: accepted
- Context issue: support live integration (monolith Issue 10)

## Context

Until now the projection is written only by the backfill script (single and bulk
`POST`s). Nothing tells the service that a document changed or was deleted in
Paperless after the backfill, and the monolith cannot ask the service what it
holds. Live sync needs a service-side contract the monolith can code against.

Constraints:

- Paperless is the source of truth; the monolith is the only writer of the
  projection.
- Simple Compose deployment, 12-factor, no new infrastructure (same constraint
  as [ADR 0001](0001-search-engine-fts5.md)).
- "Extend IAM, don't redesign": the monolith routing doc
  (`capstone-paperless-ngx/docs/search-routing.md`) already settles that the
  Search Service has no IAM of its own, that permission filtering stays in the
  monolith, and that both directions use the same `SEARCH_SERVICE_TOKEN`
  service identity.
- Delivery will be at-least-once and unordered: HTTP retries after a timeout
  resend events, and two workers can deliver changes to one document out of
  order.

## Options

| Option | Latency | New infrastructure | Handles deletes | Verdict |
| --- | --- | --- | --- | --- |
| Queue consumer (Redis/RabbitMQ/Kafka) | low | a broker to deploy, secure and monitor | yes | disproportionate for the capstone |
| Pull reconcile only (service lists, monolith diffs) | as stale as the polling period | none | only by diffing full listings | too slow for "live", and expensive at scale |
| Push change receiver (monolith calls the service on save/delete) | near real time | none: one more authenticated endpoint | yes, explicit events | **primary** |

## Decision

**Primary: a push change receiver**, `POST /api/v1/search/events`. The monolith
sends one event per Paperless change (`document.created`, `document.updated`,
`document.deleted`) from its own save/delete hooks.

**Secondary: a reconcile listing**, `GET /api/v1/search/reconcile`, which pages
through every known `document_id` with its version and `updated_at` (including
deletions). It answers "what did I miss?": the monolith diffs it against
Paperless on a schedule or after an outage and re-sends events (or runs the
backfill) for the differences. Push gives freshness; reconcile gives
correctness when pushes are lost.

### Authentication and IAM

Both endpoints reuse `require_service_token`: the same bearer secret model as
indexing and querying. No new identity is introduced and the service evaluates
no permissions. (Update: [ADR 0003](0003-service-token-scopes.md) later split the
single secret into read and write scopes; both endpoints require `search:write`.) `owner_id`
travels as plain data on the document, exactly as in the backfill, and the
monolith keeps cutting results by permission.

### Versioning, ordering and idempotency

Every event carries a `version`: the ISO-8601 instant of the change in Paperless
(the document's `modified` for create/update, the deletion time for delete).
The service keeps the version of each projection (its stored `modified`) and of
each deletion (a tombstone) and applies an event only when it is **newer**:

- create/update applies when `version` is greater than both the projection's
  version and any tombstone's version;
- delete applies when `version` is greater than any tombstone's version and not
  older than the projection's version;
- anything else is acknowledged with `200` and `result: "ignored"` (reason
  `stale_version`) without touching the index.

So redelivering an event, or delivering an old one late, never changes the
index; the monolith treats `applied` and `ignored` alike as "acknowledged" and
retries only on `5xx`/network errors. A projection with an unknown version
(written before versions existed) accepts any event.

### Deletes

A delete event removes the projection (document row and FTS entry) and records
a **tombstone** (`document_id`, `version`, `deleted_at`). The tombstone is what
rejects a stale update that arrives after the delete. A later create/update
with a newer version legitimately re-creates the document and clears the
tombstone. Tombstones are tiny and kept indefinitely; reconcile lists them as
`deleted: true`.

Compatibility with the existing endpoints:

- `POST /index` and `POST /index/bulk` stay unconditional upserts (the backfill
  reads the live Paperless state) and clear a tombstone for the same id.
- `DELETE /index/{id}` stays the rollback primitive: a hard delete of the
  projection with no tombstone, so rollback manifests keep working and a
  rolled-back document can be backfilled again.

## Consequences

- The monolith half (Issue 10) must send a monotonic `version` per document;
  Paperless `modified` already is one. Equal versions are treated as the same
  change, so two different edits within the clock granularity may be ignored;
  the reconcile diff exposes any resulting drift.
- Version comparison parses timestamps; a naive timestamp is read as UTC.
- No ordering guarantee is needed from the transport, so retries and parallel
  workers are safe, at the cost of one version lookup per event, done in the
  same SQLite transaction as the write.
- If throughput ever outgrows request/response, a queue consumer can call the
  same repository operation; the event semantics above would not change.
