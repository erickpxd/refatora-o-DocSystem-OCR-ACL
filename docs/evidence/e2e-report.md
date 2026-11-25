# E2E evidence: Search Service integration

- Result: **PASSED** (19/19 checks)
- Started: 2026-11-25T02:36:57+00:00 UTC
- Service: `search-service`, storage `sqlite`
- HTTP requests: 72; checks time: 0.32 s

| Group | Check | Result | ms |
| --- | --- | --- | ---: |
| contract | health is public and reports storage | pass | 1 |
| contract | 401 without a token | pass | 15 |
| contract | 401 with a wrong token | pass | 1 |
| contract | 403 when the token lacks the scope | pass | 2 |
| backfill | bulk seed with one invalid item | pass | 115 |
| backfill | re-seeding is idempotent | pass | 9 |
| query | text match, result shape and ranking | pass | 4 |
| query | accent-insensitive prefix match | pass | 2 |
| query | tag filters (all / any, by name and id) | pass | 7 |
| query | correspondent and document type filters | pass | 4 |
| query | created date range, undated excluded | pass | 5 |
| query | title_only | pass | 3 |
| query | pagination keeps total and order | pass | 28 |
| query | filters narrow, never widen | pass | 7 |
| live sync | create -> update -> delete, redelivery, reordering, reconcile | pass | 72 |
| rollback | DELETE removes the projection (204) | pass | 9 |
| rollback | a repeated DELETE is 404 and harmless | pass | 3 |
| rollback | re-indexing restores the document | pass | 11 |
| cleanup | everything the run created is removed | pass | 21 |

## Live sync steps played by the simulated monolith

```text
scenario sync-4a90939123 (search term: syncapiognhkin)
  - create -> applied and searchable
  - redelivering the same event -> ignored (stale_version), index unchanged
  - update -> applied; the new text is searchable, the old one is not
  - an older event delivered late (out of order) -> ignored
  - delete -> applied; gone from search; listed as a tombstone
  - redelivering the delete -> ignored
  - a stale update after the delete does not resurrect the document
  - a newer update re-creates the document and clears the tombstone
  - reconcile finds nothing to repair when in sync
  - changes made while the monolith was offline are repaired by reconcile
  - cleanup: delete everything this run created
scenario passed
```
