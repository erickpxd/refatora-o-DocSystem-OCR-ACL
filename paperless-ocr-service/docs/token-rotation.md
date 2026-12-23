# Service token rotation runbook

The OCR service authenticates the monolith's ACL with a shared secret from the
environment. The model and its reasons are in
[ADR 0001](adr/0001-service-authentication.md): this extends the monolith's
existing service-to-service secret model and adds no OIDC or JWT.

| Side | Variable | Holds |
| --- | --- | --- |
| OCR service | `OCR_SERVICE_TOKEN` | **one secret, or a comma-separated list: every listed secret is accepted** (the dual-accept window) |
| Monolith (ACL) | `OCR_SERVICE_TOKEN` | exactly one secret, the one it sends |

In the monolith's Compose files both services read the same `.env` entry; to
rotate with no downtime the service needs its own list, see
[the monolith side](#monolith-side-compose) below.

Generate a secret with at least 32 random bytes, containing no commas or
whitespace (a comma would split it into two secrets):

```bash
openssl rand -hex 32
```

Never paste a secret into a ticket, a chat or a commit, and keep it out of shell
history and `set -x` output. The service never logs a secret or echoes one in an
error: logs and audit events only carry a 12-character SHA-256 fingerprint of a
*refused* credential (see [Audit trail](#audit-trail)).

## Rotate with no downtime (dual-accept window)

Use this for a scheduled rotation or after a suspected leak.

1. **Generate** the new secret and put it in the secret store or `.env`.
2. **Accept both on the service**: list `old,new` in its `OCR_SERVICE_TOKEN`
   and restart only the service.
   ```bash
   OCR_SERVICE_TOKEN=<old>,<new>        # on the OCR service
   docker compose up -d ocr-service
   ```
   The startup log says `auth: 2 service token(s) accepted` (a count, never a
   value).
3. **Verify both work** (each must answer something other than `401`; without
   the contract headers the answer is `400 unsupported_contract_version`, which
   proves authentication passed):
   ```bash
   for t in "$OLD" "$NEW"; do
     curl -s -o /dev/null -w '%{http_code}\n' -X POST "$URL/api/v1/ocr/process" \
       -H "Authorization: Bearer $t" -F file=@/dev/null -F options='{}'
   done
   ```
4. **Switch the monolith** to `new` (its `OCR_SERVICE_TOKEN` is a single value)
   and restart or redeploy the webserver and workers. Both secrets are still
   valid, so nothing fails while instances roll over.
5. **Wait** until nothing uses the old secret. The service cannot tell which
   accepted secret a request used (by design), so check the monolith's
   deployments and their environment rather than the service log.
6. **Drop the old secret**: set the service's `OCR_SERVICE_TOKEN` to `new` and
   restart it. From now on the old one answers `401`.

Roll back at any point before step 6 by pointing the monolith back at the old
secret; it is still accepted.

## Coordinated restart (short outage accepted)

For a small deployment where a brief failure is fine: change the secret on the
service and on the monolith in the same maintenance window, restart both, and run
the check below. Requests between the two restarts get `401`; the ACL treats it
as an authentication failure (no retries) and falls back to the legacy parser,
so uploads keep working, only without the remote OCR.

## Monolith side (Compose)

`docker/docker-compose.modernized.yml` of the monolith feeds the service from
`OCR_SERVICE_TOKENS_ACCEPTED` when it is set, and from `OCR_SERVICE_TOKEN`
otherwise. So the window is:

```bash
# .env during the window
OCR_SERVICE_TOKEN=<old>                       # what the ACL sends, still old
OCR_SERVICE_TOKENS_ACCEPTED=<old>,<new>       # what the service accepts
make modernized-up
# step 4: OCR_SERVICE_TOKEN=<new>, make modernized-up
# step 6: remove OCR_SERVICE_TOKENS_ACCEPTED, make modernized-up
```

## Check after any change

```bash
# 401 with a challenge: no credential
curl -si -X POST "$URL/api/v1/ocr/process" | sed -n '1p;/^www-authenticate/Ip'
#   WWW-Authenticate: Bearer realm="ocr-service"
# 401 with error="invalid_token": a made-up secret
curl -si -X POST "$URL/api/v1/ocr/process" -H "Authorization: Bearer nope" \
  | sed -n '1p;/^www-authenticate/Ip'
#   WWW-Authenticate: Bearer realm="ocr-service", error="invalid_token"
```

## What the status codes mean for an operator

| Status | Meaning | Action |
| --- | --- | --- |
| `401` | missing, wrong or already-dropped secret | `error="invalid_token"` in `WWW-Authenticate` means a secret *was* sent but is not accepted: check what the client sends |
| `503` | no secret configured on the service (fail closed) | set `OCR_SERVICE_TOKEN`; the startup log says `OCR_SERVICE_TOKEN is not set` |

Health (`/health`, `/api/v1/ocr/health`), `/docs` and `/openapi.json` need no
credential, so Docker health checks and probes work during a rotation.

## Audit trail

Every refused request writes one JSON line on the `ocr_service.audit` logger
(stdout, alongside the service log; its level stays INFO whatever
`OCR_SERVICE_LOG_LEVEL` says). Abridged example (the log schema's always-present
null fields are left out):

```json
{"timestamp": "2026-11-23T14:02:11.482+00:00", "level": "WARNING",
 "service": "ocr-service", "logger": "ocr_service.audit",
 "event": "audit.auth_denied", "category": "auth", "outcome": "invalid_token",
 "http_status": 401, "error_code": "unauthorized",
 "request_id": "9d1c…", "trace_id": "9d1c…", "client_ip": "172.19.0.5",
 "method": "POST", "path": "/api/v1/ocr/process", "token_fp": "3f1a9c0b72de"}
```

| `outcome` | Status | Level | Meaning |
| --- | --- | --- | --- |
| `missing_token` | 401 | WARNING | no `Authorization: Bearer`, or another scheme |
| `invalid_token` | 401 | WARNING | a bearer value that matches no accepted secret |
| `service_misconfigured` | 503 | ERROR | no secret configured (one event per refused request) |

Find them:

```bash
docker compose logs ocr-service | jq -c 'select(.event == "audit.auth_denied")'
```

**Redaction policy.** The `Authorization` header and the secret are never logged,
nor is any request body. `token_fp` is the first 12 hex characters of the SHA-256
of the *presented* value, which lets you tell "one client with a stale secret"
from "many probes" without revealing anything; it is `null` when no bearer value
was sent and on `503`. `request_id` is the caller's `X-Request-ID`, cut to 128
characters (`unknown` when absent); `client_ip` is the TCP peer, which behind the
Compose network is the calling container, and `X-Forwarded-For` is not trusted.
Accepted requests write no audit event (the service log has them).
