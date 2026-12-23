# ADR 0004: Server-side request ids and structured access logs

- Status: accepted
- Context issue: structured access logs, server-side request IDs and audit events

## Context

Application events (`ocr.request.succeeded/failed`) were JSON, but the rest of the
trail was not: a request without `X-Request-ID` was logged as `unknown`, the
limiter, authentication and body cap each fell back to `unknown` on their own,
uvicorn wrote its access line in plain text with neither the request id nor the
caller, and a request refused before the route (`401`, `429`, `413`) left no
access record at all.

## Decision

One outermost ASGI middleware, `ocr_service/access.py`, owns both concerns.

**Request id.** The caller's `X-Request-ID` is kept when it is 1-128 printable
ASCII characters with no spaces. Anything else (absent, empty, longer, spaces,
control or non-ASCII bytes) is replaced by a UUID4. The resolved id is written
back into the request headers, so every inner layer and the route read the same
value without each repeating the fallback, and it is returned in the
`X-Request-ID` response header. Replacing rather than truncating an oversized id
keeps the header, the body and the log in agreement.

**Access log.** One `http.access` event per HTTP request on `ocr_service.access`,
written when the response is complete: `method`, `path` (no query string),
`http_status`, `latency_ms`, `request_id` (also as `trace_id`), `client_ip` and
`token_fp`. Level is INFO below 400, WARNING for 4xx, ERROR for 5xx. Because it is
outermost it also records what inner layers refuse. `token_fp` is the 12-character
SHA-256 fingerprint of the presented Bearer value (the same function the audit
trail uses); the credential and the query string are never written.

**uvicorn.** `setup_logging` takes over `uvicorn` and `uvicorn.error` so startup
and error lines are JSON, and silences `uvicorn.access`. The image also starts
uvicorn with `--no-access-log`, so the plain-text line is not produced at all.

The access event is the *what happened*; the *why* stays in the events that
already carry the same `request_id`: `audit.auth_denied`, `audit.rate_limited`
and `ocr.request.failed`. Join on `request_id`.

## Consequences

- **A caller that sends no header gets `400 request_id_mismatch`** on the process
  endpoints, because the contract requires `options.request_id` to equal the
  header and the minted id cannot equal what the body says. That is correct (the
  header is mandatory in the contract); the answer, its body and the log all carry
  the minted id, so the caller can still correlate. Health and docs requests are
  unaffected.
- **A client-supplied id is trusted only as an opaque label.** It is
  attacker-controlled: it is validated, never interpreted, and must not be used
  as a security identity.
- **An unhandled exception** is logged as `500` with its request id, but the
  response is produced by Starlette outside this middleware, so it carries no
  `X-Request-ID` header. Known routes catch engine failures and answer
  `engine_error` with the id.
- **`OCR_SERVICE_LOG_LEVEL=WARNING`** (or higher) drops the successful access
  events, as it does the other INFO lines. The audit logger keeps its own level.
- **Health checks are logged too** (every request, as the issue asks). The image
  probes every 10 s; filter `path` in the log pipeline if that is noise.
- `error_code` is `null` in the access event: the middleware sees the status, not
  the application's reason.

## Alternatives considered

- **Keep uvicorn's access log and give it a JSON formatter.** It cannot know the
  request id or the credential, and its fields are fixed by uvicorn, so it could
  never carry the id the rest of the service uses.
- **`BaseHTTPMiddleware`.** Simpler, but it runs the application in a separate
  task and wraps the body stream, which the streaming body cap deliberately avoids.
- **A `contextvars` request id** read by a logging filter. It would stamp even
  third-party lines, but the existing events already pass `trace_id`/`request_id`
  explicitly, and the header rewrite gives the same single source without hidden
  state.
