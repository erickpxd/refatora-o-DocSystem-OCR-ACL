# ADR 0003: Scoped service tokens, rotation and the 401 challenge

- Status: accepted
- Context issue: harden the service token model

## Context

One shared `SEARCH_SERVICE_TOKEN` guarded every route, so a caller that only
needs to search (the monolith's query path) could also index, delete and replay
events. A leaked read credential was a full write credential. 401 answers also
lacked the `WWW-Authenticate` header that RFC 6750 requires, errors had no
common machine-readable shape, and nothing said how to change a secret without
breaking the monolith.

Constraint: the capstone forbids redesigning IAM.

## Decision

**This extends the monolith's existing service-to-service secret model; it does
not replace it.** The monolith already authenticates its internal services
(Search Service, the OCR ACL) with a shared bearer secret in an environment
variable, as described in `capstone-paperless-ngx/docs/search-routing.md`. The
Search Service keeps exactly that: a shared secret in an environment variable,
checked with a constant-time comparison. There is no OIDC, no JWT, no user
identity, no token issuing endpoint and no database of credentials. The service
still evaluates no document permissions; those stay in the monolith.

What changes is that one secret can now be split into two, each one a scope:

| Variable | Scope | Routes |
| --- | --- | --- |
| `SEARCH_SERVICE_READ_TOKEN` | `search:read` | `GET /api/v1/search/query` |
| `SEARCH_SERVICE_WRITE_TOKEN` | `search:write` | `POST /index`, `POST /index/bulk`, `POST /events`, `GET /reconcile`, `DELETE /index/{id}` |
| `SEARCH_SERVICE_TOKEN` | both | everything (the original behaviour) |

- `reconcile` is a write-scope route on purpose. It lists every known
  `document_id` with its version, and it is only used by the sync job that
  already holds the write secret, so the read secret (the one the search UI path
  carries) cannot enumerate the index.
- A secret grants exactly the scopes of the variable it sits in. A read secret
  presented to a write route is `403`, and the other way round. Putting the same
  value in both variables grants both.
- `SEARCH_SERVICE_TOKEN` stays supported so existing deployments keep working
  unchanged. It is the "one secret for everything" mode, and the service logs a
  startup warning while it is the only secret configured.
- Every variable takes a comma-separated list. During a rotation both the old
  and the new value are listed and both are accepted; see
  [the rotation runbook](../token-rotation.md).

### Answers

| Status | When | `WWW-Authenticate` |
| --- | --- | --- |
| `401` | no bearer credential, an empty one, another scheme, or an unknown secret | `Bearer realm="search-service"`, plus `error="invalid_token"` when a secret was sent |
| `403` | a known secret that lacks the scope of the route | `Bearer realm="search-service", error="insufficient_scope", scope="search:write"` |
| `503` | **only** misconfiguration: no secret is configured for the scope the route needs | none (retrying with other credentials cannot help) |

All three are `application/problem+json` (RFC 9457) with `type`, `title`,
`status` and `detail`. `type` is a stable `urn:paperless-search:problem:*`
identifier (`token-missing`, `token-invalid`, `insufficient-scope`,
`token-not-configured`), so callers branch on it instead of parsing text. The
`detail` text names the scope but never a secret or the name of a variable.

A missing credential gets a bare challenge with no error code, as RFC 6750
§3.1 asks; a wrong one gets `invalid_token`. `403` is used for the scope
failure rather than `401` because the caller is identified and a different
secret, not a retry, is what fixes it.

### Hygiene

- Secrets are compared as bytes with `hmac.compare_digest`, against every
  configured secret with no early exit, so timing does not reveal which one
  matched. (Encoding to bytes also fixes a latent `500` for a non-ASCII header.)
- Blank list entries are dropped, so an empty bearer value can never match an
  empty configured secret.
- Secrets never appear in responses or logs. Denials are logged with the reason
  and the scope, and the startup line reports only counts.

## Alternatives considered

| Option | Why not |
| --- | --- |
| Keep one token, document the risk | leaves read = write |
| JWT/OIDC with scopes in claims | an IAM redesign, which the capstone forbids, plus a key distribution problem |
| Per-route secrets (one per endpoint) | many variables to rotate and no real isolation beyond read versus write |
| Hot reload of secrets from a file | needs a watcher and a secret store; a restart with a dual-accept window is enough at this scale |
| `401` for a wrong scope | would tell a correct client to re-authenticate with the same secret |

## Consequences

- Deployments that set only `SEARCH_SERVICE_TOKEN` behave as before, apart from
  the new response body and header. A client that read `{"detail": ...}` still
  finds `detail`; one that matched the old `503` text must match `type` instead.
- To benefit from the split, the monolith has to send the write secret on
  backfill, events and reconcile calls and the read secret on query. That change
  lives in `capstone-paperless-ngx` and is not part of this repository.
- Changing a secret needs a restart of the service (the environment is the
  source), which the runbook turns into a no-downtime sequence.
