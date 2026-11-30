# ADR 0003: Rate limiting on the process endpoints

- Status: accepted
- Context issue: add rate limiting on OCR endpoints

## Context

OCR is CPU-heavy and nothing throttled it. A runaway loop in the monolith or a
leaked token could keep every uvicorn worker busy and starve legitimate
documents. The Search Service already limits per address and per token; the OCR
service had no equivalent.

## Decision

Fixed-window counters in `ocr_service/ratelimit.py`, in the shape the Search
Service uses, on `POST /api/v1/ocr/process` and `POST /v1/ocr` only:

- **per client IP, before authentication**: it also throttles token guessing and
  floods of malformed requests;
- **per token, after authentication**: one credential cannot use more than its
  share from any number of addresses. The key is a SHA-256 of the secret; the
  secret is never stored or logged. During a rotation the old and the new secret
  have separate budgets.

Request path: IP limit → authentication → token limit → body cap → route.

A refusal is `429` as `application/problem+json` (`rate_limited`,
`retryable: true`) with `Retry-After` (whole seconds until the window rolls over,
at least 1) and `RateLimit-Limit/Remaining/Reset`. It is answered **without
reading the request body** and with `Connection: close`, so shedding load does not
cost the upload. Each refusal writes one `audit.rate_limited` event (request id,
client address, subject, limit, token fingerprint; never the secret) on the audit
logger from ADR 0001.

Health, `/docs` and `/openapi.json` are **not counted and never limited**, so
Docker health checks and probes keep working under load. Only `POST` to the two
process paths is limited.

Configuration (`.env.example`): `OCR_RATE_LIMIT_ENABLED` (default `true`),
`OCR_RATE_LIMIT_WINDOW_SECONDS` (60), `OCR_RATE_LIMIT_TOKEN_REQUESTS` (120),
`OCR_RATE_LIMIT_IP_REQUESTS` (240). Invalid values stop the service at startup.
The defaults stop a runaway loop (hundreds per minute) without touching the
monolith's normal traffic: with two workers a document takes from a fraction of a
second to several seconds, so a legitimate caller cannot reach 240 a minute.

## Consequences

- **Defense in depth, not a perimeter.** It limits the blast radius of a bad
  caller on the internal network. It does not replace TLS, network policy, or the
  edge in front of the monolith.
- **The budgets are per worker process.** State is in memory and the image runs
  uvicorn with `--workers 2`; each worker counts on its own and connections are
  spread between them. Measured on the container with a budget of 10 per token:
  20 requests were accepted and 40 refused, so the service-wide ceiling is
  `workers × configured value`. Configure with that in mind (the startup log line
  says "per worker process"). A restart resets the counters.
- **A fixed window allows up to twice the limit** across a window boundary.
- **`X-Forwarded-For` is not trusted** (a caller can forge it). Behind a proxy every
  request shares the proxy's address, so the per-IP budget loses meaning and the
  per-token budget is the one that tells callers apart.
- **How the ACL reacts.** The monolith's ACL already treats `429` as retryable: it
  retries with its own exponential backoff (it does not read `Retry-After`), and
  after its last attempt it falls back to the legacy parser, so a limited upload
  still succeeds, only locally. Do not raise `OCR_ACL_MAX_ATTEMPTS` to "wait out"
  a limit.
- **Memory is bounded**: at most 10 000 keys are tracked; a flood of spoofed
  addresses cannot grow the table.

## Alternatives considered

- **A shared counter** (Redis or a file) for exact service-wide limits: a new
  dependency and a new failure mode for an internal safety net. The per-worker
  ceiling is documented instead.
- **Limiting concurrency** (in-flight requests) instead of rate: closer to CPU
  saturation, but it needs queueing or shedding semantics the monolith's
  retry logic does not expect. Worth revisiting if the rate limit proves too
  coarse.
- **Rate limiting at a reverse proxy only**: right as an additional layer where a
  proxy exists, but the Compose stack has none, so the default deployment would be
  unprotected.
