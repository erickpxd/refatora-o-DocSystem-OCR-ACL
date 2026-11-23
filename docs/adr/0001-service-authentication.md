# ADR 0001: Service authentication extends the shared-secret model

- Status: accepted
- Context issue: Security and IAM (extend existing model)

## Context

The OCR service accepted one static `OCR_SERVICE_TOKEN`, compared in constant time
and failing closed when unset. That core is sound. Around it: no rotation
procedure (changing the secret meant an outage), a `401` without the
`WWW-Authenticate` header RFC 6750 requires, authentication failures that were
never logged (no trail for an incident), and a question whether health and
processing should carry different scopes.

Constraint: the capstone forbids redesigning IAM.

## Decision

**This extends the monolith's existing service-to-service secret model; it does
not replace it.** The monolith already authenticates its internal services (the
OCR ACL, the Search Service) with a shared bearer secret in an environment
variable, and the Search Service hardened the same model in its ADR 0003. The OCR
service follows it: a shared secret in `OCR_SERVICE_TOKEN`, a constant-time
comparison, fail closed. There is no OIDC, no JWT, no user identity, no token
issuing endpoint and no credential database. Document permissions stay in the
monolith.

What is added:

- **Rotation.** `OCR_SERVICE_TOKEN` may list several secrets, comma-separated, and
  every one is accepted: that is the dual-accept window of a no-downtime
  rotation. All are compared without an early exit. Runbook:
  [token-rotation.md](../token-rotation.md).
- **RFC 6750 challenge.** `401` carries `WWW-Authenticate: Bearer
  realm="ocr-service"`, plus `error="invalid_token"` when a secret was sent but
  is not accepted. `503` (no secret configured) carries none: other credentials
  cannot help. Both stay `application/problem+json` with the contract's error
  envelope, and the OpenAPI document declares the header.
- **Audit trail.** Every `401` and every `503` writes one `audit.auth_denied` JSON
  event (timestamp, request id, client address, outcome, status, a short
  fingerprint of a refused credential) on a dedicated logger whose level does not
  depend on the service log level. No secret, no `Authorization` header and no
  body is ever logged.

### Scopes: deliberately none

Health (and `/docs`, `/openapi.json`) stay open and processing is the single
protected scope. The only caller is the ACL, which needs exactly the process
endpoint; splitting a read and a write scope, as the Search Service does, would
add configuration with nothing to separate. Health stays open because Docker
health checks and probes must work without a secret, and it reveals only
availability and the Tesseract version. If a second caller with different needs
appears, scoped secrets can be added in the Search Service's shape without
changing this decision.

## Consequences

- Rotation is possible with no failing window; both rotation and the coordinated
  restart are documented, including the monolith's Compose variable.
- A secret must not contain a comma or whitespace; the runbook says how to
  generate one.
- Brute-forcing is visible in the audit trail (repeated `invalid_token` from one
  `client_ip`) but not throttled here: rate limiting belongs at the network edge
  for an internal-only service.
- `client_ip` is the TCP peer. Behind a trusting proxy it would be the proxy;
  `X-Forwarded-For` is deliberately not read, since a caller can forge it.

## Alternatives rejected

- **mTLS or JWT/OIDC**: an IAM redesign, out of scope for the capstone, and heavier
  than one internal caller needs.
- **Per-scope secrets**: see above.
- **Logging the presented credential to help debugging**: a leaked log would leak
  the secret; the fingerprint answers "which credential" without that risk.
