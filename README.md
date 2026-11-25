# Search Service

[![pipeline main](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/badges/main/pipeline.svg?key_text=main)](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/pipelines?ref=main)
[![pipeline develop](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/badges/develop/pipeline.svg?key_text=develop)](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/pipelines?ref=develop)

Fundação independente da fase 2. A API autentica indexação e consulta com
Bearer token (com escopos de leitura e escrita) e persiste documentos em um banco SQLite pertencente ao serviço.
O contrato de repositório permite trocar o mecanismo sem acoplar casos de uso.

- `POST /api/v1/search/index`
- `POST /api/v1/search/index/bulk` (upsert em lote, com resultado por item)
- `DELETE /api/v1/search/index/{document_id}` (remove a projeção durante rollback)
- `POST /api/v1/search/events` (callback de mudança do monólito: criar, atualizar, remover)
- `GET /api/v1/search/reconcile` (lista o que o serviço conhece, para o monólito reconciliar)
- `GET /api/v1/search/query?q=...`
- Swagger UI: `/docs`
- OpenAPI: `/openapi.json`
- Saúde e storage: `/health`

## API contract (OpenAPI)

**The application is the single source of truth.** Routes, Pydantic models and
their constraints define the contract; FastAPI serves it live at
`/openapi.json` (and `/docs`), and [`openapi.yaml`](openapi.yaml) is that same
document committed as a file for people and tools that prefer one. The file is
**generated, never edited by hand**:

```bash
# change a route or model, then:
make openapi          # regenerate openapi.yaml from the app
make openapi-check    # fail if the committed file is stale (also part of `make check`)
```

What keeps the two from drifting (all run by the `pytest` CI job, so a red
check blocks the merge):

- `tests/test_openapi_contract.py`: the committed file must equal the app's
  document exactly (any new, removed or changed path, method, security scheme,
  status code or schema constraint fails with the path that differs), and the
  intended contract is pinned as literals: the operation list with each
  operation's status codes, the `bearerAuth` scheme, 401/503 on every protected
  route, and every field limit. Regenerating the file therefore cannot silently
  weaken a limit; that needs a deliberate test change.
- `tests/test_openapi_behavior.py`: the running app is probed with the spec as
  the script: every min/max (strings, arrays, numbers) at the limit and just
  past it on every write path, every protected route with a missing, wrong and
  unconfigured token, and every documented status must be reachable while no
  undocumented status may be returned.

### Responses and errors

| Status | Where | Body |
| --- | --- | --- |
| `401` | every protected route: missing, empty or unknown token; carries `WWW-Authenticate: Bearer ...` | problem+json |
| `403` | every protected route: a valid token without the scope the route needs; carries `WWW-Authenticate: Bearer ... error="insufficient_scope"` | problem+json |
| `429` | every protected route: too many requests from this address or with this token in the window; carries `Retry-After` | `{"code": "rate_limited", "message": "..."}` |
| `503` | every protected route: no token configured for the scope (a misconfiguration only); `/health`: storage unavailable | problem+json; the health body for `/health` |
| `404` | `DELETE /index/{id}`: not indexed | `{"code": "document_not_found", "message": "..."}` |
| `413` | `POST /index/bulk`: too many items (`batch_too_large`) or body too large (`payload_too_large`) | `{"code", "message"}` |
| `422` | any request with an invalid parameter or body (FastAPI validation) | `{"detail": [{"loc", "msg", "type"}, ...]}` |

Authentication is decided before validation, so a request without a valid token
gets `401`/`403`/`503` even when it is also malformed. The auth answers are
`application/problem+json` (`type`, `title`, `status`, `detail`); branch on the
stable `type` (`urn:paperless-search:problem:token-missing`, `token-invalid`,
`insufficient-scope`, `token-not-configured`), not on the text. In a bulk request an invalid
*item* is not a `422`: it comes back `failed` with a `reason` inside the `200`
response.

### Field limits

Enforced by the app and published in `openapi.yaml`:

| Field | Limit |
| --- | --- |
| `document_id` (body, path) | 1 to 128 characters |
| `title` | 1 to 512 characters |
| `content` | at most 5,000,000 characters (was unbounded) |
| `tags` (body) | at most 100; a structured tag `name` is 1 to 128 characters |
| `correspondent`, `document_type` | at most 256 characters |
| `created` | at most 32 characters |
| `added`, `modified` | at most 64 characters |
| event `version` / `event_id` | 1 to 64 / at most 128 characters |
| query `q` | 1 to 512 characters and at most 32 distinct terms (`422` beyond either) |
| query `tags` filter | at most 50 values of at most 128 characters (was unbounded) |
| query `limit` / `offset` | `1..100` (default 10) / `>= 0` (default 0) |
| reconcile `limit` / `after` | `1..1000` (default 500) / at most 128 characters |
| bulk `documents` | at least 1; at most `SEARCH_BULK_MAX_ITEMS` (default 500) |
| bulk request body | at most `SEARCH_BULK_MAX_BYTES` (default 10 MiB) |
| any other request body | at most `SEARCH_MAX_BODY_BYTES` (default 10 MiB), `413` |
| query string, any route | at most `SEARCH_MAX_QUERY_STRING_BYTES` (default 16 KiB), `414` |

The two bulk caps are runtime settings, so the spec states their variable names
and defaults (`x-max-items-env`, `x-max-items-default`, and the operation
description) instead of a fixed `maxItems`; the tests check the defaults.

## Request and payload limits

Three layers stop an oversized or pathological request, cheapest first. Layers
1 and 2 run before routing, authentication and validation, so an attacker pays
no parsing cost and needs no token to get a clean refusal.

| Layer | Limit | Setting (default) | Answer |
| --- | --- | --- | --- |
| 1. query string | bytes of the raw query string, every route | `SEARCH_MAX_QUERY_STRING_BYTES` (16384) | `414` `{"code": "query_string_too_long"}` |
| 2. body | bytes of the body of every route but bulk, counted as it streams (a lying or missing `Content-Length` is cut off too) | `SEARCH_MAX_BODY_BYTES` (10 MiB) | `413` `{"code": "payload_too_large"}` |
| 2. bulk body | bytes of the bulk body | `SEARCH_BULK_MAX_BYTES` (10 MiB) | `413` `payload_too_large` |
| 3. fields | `max_length` / `maxItems` of every field, `q` length and distinct terms (see the table above) | fixed, published in `openapi.yaml` | `422` |

Notes:

- The 10 MiB defaults line up with the monolith's OCR ACL upload cap
  (`OCR_MOCK_MAX_UPLOAD_BYTES`, 10485760) and hold a single `content` of the full
  5,000,000 characters of ordinary text. A document made mostly of 3 to 4 byte
  characters can reach 413 before it can reach the 5,000,000 character `422`;
  raise `SEARCH_MAX_BODY_BYTES` if the corpus needs it.
- Each limit is read per request, a non-positive or non-numeric value stops the
  service at startup, and an oversized request is never stored.
- `q` is matched as quoted prefix terms (no FTS syntax from the user), so the
  number of distinct terms, not its characters, is what drives query cost; it is
  capped at 32. `limit` is at most 100 per page, and `tags` at most 50 values.

### Reverse proxy and server settings

The app enforces the limits itself, so the service is safe without a proxy, but
the gateway in front of it should refuse oversized requests earlier still and
must not be more permissive than the service:

```nginx
# monolith gateway / reverse proxy in front of http://search-service:8002
client_max_body_size        10m;      # SEARCH_MAX_BODY_BYTES / SEARCH_BULK_MAX_BYTES
large_client_header_buffers 4 16k;    # request line + headers, incl. the query string
client_body_timeout         15s;      # slow-body clients
```

Under uvicorn (h11) the request line and headers together are also limited to
16 KiB by default (a longer one gets `400` before the app sees it); change it
with `--h11-max-incomplete-event-size` only together with
`SEARCH_MAX_QUERY_STRING_BYTES`. In Compose the settings are plain environment
variables of the `search-service` container.

## Distributed tracing (OpenTelemetry)

Tracing is **off by default and costs nothing while off**: no SDK is started and
no span is created. It turns on when an OTLP/HTTP endpoint is configured, using
the standard OpenTelemetry variables, so the same settings work for every service
of the stack.

| Variable | Default | Meaning |
| --- | --- | --- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` (or `..._TRACES_ENDPOINT`) | unset = **off** | OTLP over HTTP, e.g. `http://jaeger:4318` (the exporter appends `/v1/traces`) |
| `OTEL_SERVICE_NAME` | `search-service` | service name on every span |
| `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG` | `parentbased_always_on` | `always_on`, `always_off`, `traceidratio`, `parentbased_always_on`, `parentbased_always_off`, `parentbased_traceidratio` (the ratio argument is 0 to 1) |
| `OTEL_SDK_DISABLED=true`, `OTEL_TRACES_EXPORTER=none` | unset | force tracing off even with an endpoint |
| `OTEL_EXPORTER_OTLP_HEADERS`, `OTEL_RESOURCE_ATTRIBUTES`... | unset | read by the SDK (headers are never logged) |

Only `http/protobuf` is supported; any other `OTEL_EXPORTER_OTLP_PROTOCOL`, an
unknown sampler or an invalid ratio stops startup. The startup log records
whether tracing is on, the endpoint without credentials or path, the service name
and the sampler.

**Context propagation.** An incoming W3C `traceparent` (and `tracestate`) is
extracted, so a request made by the monolith continues the monolith's trace: the
server span is its child, and the caller's sampling decision is honoured by the
default sampler (an unsampled parent produces no spans). The response carries a
`traceparent` with the same trace id and the id of the span this service
recorded, and the `trace_id` in the logs and the [audit event](#audit-log) is the
same, so a trace, its log lines and its audit events join on one id. Without a
`traceparent` a new trace starts.

**Spans.**

| Span | Kind | Attributes |
| --- | --- | --- |
| `<METHOD> <route template>`, e.g. `POST /api/v1/search/index` | server | `http.request.method`, `http.route`, `http.response.status_code`, `search.request_id`, `search.action`, `search.outcome`, `search.document_id` (when the request concerns one document), `search.document_count`, `search.duration_ms`; status `ERROR` on a 5xx, with the exception recorded |
| `sqlite <operation>`: `index`, `index_many`, `apply_change`, `get`, `search`, `list_projections`, `delete` | client | `db.system=sqlite`, `db.operation`, and where safe `search.document_id`, `search.batch_size`, `search.change_kind`, `search.limit`, `search.offset`, `search.query_terms` |

Attribute policy: identifiers and counts only. Never the query text, document
fields, headers or tokens, and never the raw path (a delete's path holds a
document id; the route template is recorded instead). `/health` and `/metrics`
are not traced, so probes and scrapes do not drown real traces. A repository span
covers the synchronous SQLite work of one call.

### Run it with Jaeger

```bash
cp .env.example .env
docker compose -f docker-compose.yml -f docker-compose.tracing.yml \
               -f docker-compose.debug.yml up -d --build
```

[`docker-compose.tracing.yml`](docker-compose.tracing.yml) adds
`jaegertracing/all-in-one`, points the service at `http://jaeger:4318` over the
internal network, and publishes only the Jaeger UI on `http://127.0.0.1:16686`
(the debug override publishes the service on `127.0.0.1:8002`). Then send a
request that carries a trace, as the monolith would:

```bash
TRACE=4bf92f3577b34da6a3ce929d0e0e4736
curl -s -XPOST http://127.0.0.1:8002/api/v1/search/index \
  -H "Authorization: Bearer $SEARCH_SERVICE_WRITE_TOKEN" \
  -H "traceparent: 00-$TRACE-00f067aa0ba902b7-01" \
  -H 'Content-Type: application/json' \
  -d '{"document_id": "trace-1", "title": "t", "content": "c"}'

# open http://127.0.0.1:16686/trace/$TRACE   (service: search-service)
curl -s "http://127.0.0.1:16686/api/traces/$TRACE"   # the same, as JSON
```

You see `POST /api/v1/search/index` as a child of span `00f067aa0ba902b7` with a
`sqlite index` span under it. This was run for real against Jaeger 1.65 with the
hardened container (read-only filesystem included). For Tempo or another
collector, set `OTEL_EXPORTER_OTLP_ENDPOINT` to its OTLP/HTTP address (port 4318)
and skip the tracing override. The unit tests export to an in-process OTLP
collector and assert on the protobuf it receives.

### Coordination with the monolith

For a monolith, search service and SQLite trace, the monolith (the ACL client of
`capstone-paperless-ngx`) must send `traceparent` (and, optionally,
`X-Request-ID`) on its calls to this service, which its OpenTelemetry HTTP client
instrumentation does by itself, and export to the same collector. Nothing else is
needed here. Even with tracing off the service still honours `traceparent` and
`X-Request-ID` in its logs and responses, see
[Structured logging](#structured-logging-and-correlation).

## Metrics (Prometheus)

`GET /metrics` serves the Prometheus text format (`text/plain; version=0.0.4`).
It is unauthenticated, like `/health`, and is not rate limited, audited or logged
above `DEBUG`: keep it on the internal network (do not publish it through the
gateway). `SEARCH_METRICS_ENABLED=false` turns it into a `404`.

| Series | Type | Labels | Meaning |
| --- | --- | --- | --- |
| `search_http_requests_total` | counter | `method`, `route`, `status` | requests, including those refused by the limits, auth and rate limiting |
| `search_http_request_duration_seconds` | histogram | `method`, `route` | time to serve a request (buckets 5 ms to 10 s) |
| `search_index_operations_total` | counter | `operation`, `outcome` | `operation` is `index`, `bulk_item`, `change_event` or `delete`; `outcome` is `success`, `failure`, `ignored` (a stale event) or `not_found` |
| `search_query_matches` | histogram | none | number of matches (`total`) per query; the `le="0"` bucket is the zero-result rate |
| `search_storage_up` | gauge | none | `1` when the storage ping succeeds, measured at each scrape |
| `search_service_info` | gauge | `version` | constant `1` |
| `process_*` | various | none | resident and virtual memory, open file descriptors, CPU seconds (Linux) |

**Cardinality.** Every label comes from a closed set. `route` is the route
*template* (`/api/v1/search/index/{document_id}`), never the raw path, and every
path that is not part of the API shares one `unmatched` value, so a scanner cannot
create series. No series has a query text, `document_id`, tag, token or address
label; a test fails if one appears.

### Scrape configuration

[`docs/observability/prometheus.yml`](docs/observability/prometheus.yml) and
[`docs/observability/alerts.yml`](docs/observability/alerts.yml) are ready to use.
A Compose snippet that adds Prometheus next to the service:

```yaml
services:
  prometheus:
    image: prom/prometheus:v2.55.1
    volumes:
      - ./docs/observability/prometheus.yml:/etc/prometheus/prometheus.yml:ro
      - ./docs/observability/alerts.yml:/etc/prometheus/alerts.yml:ro
    ports:
      - "9090:9090"   # local only; do not expose it publicly
    depends_on:
      - search-service
```

### Example queries and alerts

```promql
# 5xx ratio of the API over 5 minutes (the SearchHighErrorRate alert uses > 0.05)
sum(rate(search_http_requests_total{route=~"/api/.*", status=~"5.."}[5m]))
  / sum(rate(search_http_requests_total{route=~"/api/.*"}[5m]))

# p95 latency of the search path (the SearchQueryLatencyP95High alert uses > 0.5 s)
histogram_quantile(0.95, sum by (le) (
  rate(search_http_request_duration_seconds_bucket{route="/api/v1/search/query"}[5m])))

# share of queries that match nothing
sum(rate(search_query_matches_bucket{le="0.0"}[15m])) / sum(rate(search_query_matches_count[15m]))

# index writes per outcome
sum by (operation, outcome) (rate(search_index_operations_total[5m]))
```

The alert file also covers the storage ping (`search_storage_up == 0`), failing
index writes and a target that cannot be scraped. A test checks that the files
parse and that every metric they reference exists.

## Structured logging and correlation

Everything the service writes to stdout is **one JSON object per line**,
including uvicorn's own startup lines (the container starts with
`--no-access-log`, because the request line below replaces it).

```json
{"ts": "2026-11-19T15:25:33.919+00:00", "level": "WARNING",
 "logger": "search_service.request", "message": "request completed",
 "service": "search-service", "request_id": "acl-9",
 "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736", "method": "DELETE",
 "path": "/api/v1/search/index/missing", "status": 404, "latency_ms": 1.69,
 "client_ip": "10.0.0.5", "error_code": "document_not_found"}
```

Every line has `ts` (UTC), `level`, `logger`, `message` and `service`. A line
written while a request is in flight also has `request_id` and `trace_id`, so
application logs, the access line and the [audit event](#audit-log) of one request
share the same ids, and can be joined with the monolith's ACL logs. The access
line adds `method`, `path`, `status`, `latency_ms`, `client_ip` and, when the
status is 4xx/5xx, a stable `error_code`: the `code` of the error body
(`payload_too_large`, `document_not_found`, `rate_limited`...), the problem type
of an auth failure (`token-missing`, `token-invalid`, `insufficient-scope`,
`token-not-configured`), `validation_error` for a `422`, or `internal_error`.
An unhandled exception is logged once with its traceback, and answered as a `500`
`{"code": "internal_error"}` that still carries the correlation headers.

**Correlation headers** (answered on every response, `/health` included):

| Header | Incoming | Outgoing |
| --- | --- | --- |
| `X-Request-ID` | kept when 1 to 64 characters of `[A-Za-z0-9._:-]`, else replaced by a generated id | the id used in the logs |
| `traceparent` | W3C Trace Context version `00`; its trace id is kept. An invalid, all-zero or missing one is replaced by a generated trace id | same trace id, a new span id for this service, the caller's flags |

The two ids are independent: send the monolith's ACL `trace_id` as `X-Request-ID`
and/or as a `traceparent` trace id, and search either in the logs.

**Levels.** `SEARCH_SERVICE_LOG_LEVEL` (`DEBUG`, `INFO`, `WARNING`, `ERROR`,
`CRITICAL`; default `INFO`; an invalid value stops startup).

| Level | Adds |
| --- | --- |
| `INFO` (default) | one `request completed` line per request (2xx/3xx `INFO`, 4xx `WARNING`, 5xx `ERROR`; a healthy `/health` is `DEBUG`), startup summary, auth and rate limit warnings |
| `DEBUG` | `request received` with the query parameters (names and values cut to 64 characters, at most 20) and `query executed` with query length, term count, the filters used, `returned` and `total` |

Even at `DEBUG` the service never logs headers (so no token), request or response
bodies, or document fields. Query text appears only at `DEBUG`, truncated; at
`INFO` and above the query string is never logged. The audit trail keeps its
`INFO` level whatever this variable says, so raising it to `WARNING` cannot drop
mutation evidence.

**Startup.** One `search service starting` line records the effective
configuration: version, log level, database path, whether auth is enabled and how
many read, write and shared secrets are configured (counts, never values), the
body, query string, bulk and field limits, and the rate limit and audit settings.

## Audit log

Every request to `/api/v1/search/*` that changes the index, is refused, or fails
validation writes **one JSON line** to stdout through the `search_service.audit`
logger, so migration evidence and incident response can answer who changed what.
The `request_id` and `trace_id` are the correlation ids described under
[Structured logging](#structured-logging-and-correlation).

```json
{"ts": "2026-11-19T15:02:41.132+00:00", "level": "INFO",
 "logger": "search_service.audit", "message": "audit", "service": "search-service",
 "event": "audit", "request_id": "demo-1", "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
 "category": "mutation", "action": "index", "outcome": "success", "status": 200,
 "latency_ms": 18.83, "client_ip": "10.0.0.5", "token_fp": "091faaa08d4a",
 "authenticated": true, "document_ids": ["d1"], "document_count": 1,
 "document_ids_truncated": false, "detail": {}}
```

| Field | Meaning |
| --- | --- |
| `ts` | UTC time of the event, millisecond precision |
| `request_id` | the `X-Request-ID` of the request |
| `category` | `mutation` (index, bulk, events, delete), `read` (query, reconcile), `auth` (a `401`/`403`) |
| `action` | `index`, `bulk_index`, `change_event`, `delete`, `query`, `reconcile`, `unknown` |
| `outcome` | `success`, `auth_failed`, `not_found`, `rate_limited`, `rejected` (4xx such as `413`/`414`/`422`), `unavailable` (`503`), `error` (5xx) |
| `status`, `latency_ms` | HTTP status and time to the last response byte |
| `token_fp` | first 12 hex characters of the SHA-256 of the bearer value; `null` when none was sent |
| `authenticated` | whether the token passed authentication and scope checks |
| `document_ids`, `document_count`, `document_ids_truncated` | ids touched (at most `SEARCH_AUDIT_MAX_DOCUMENT_IDS`), the real total, and whether the list was cut |
| `detail` | small counts and codes only: bulk `indexed`/`failed`; event `event_type`, `event_id`, `applied`; query `q_chars`, `terms`, `limit`, `offset`, `returned`, `total` |

Refusals and failures are logged at `WARNING`, successes at `INFO`.

**What is never logged (redaction policy).**

- **Secrets:** the bearer value never appears. `token_fp` identifies a credential
  without revealing it (a wrong token logs the fingerprint of the wrong value,
  which is how a guessing client is told apart from the monolith).
- **Content:** no title, content, tag, correspondent or other document field, and
  no query text: a query is logged as its length and term count only. Bulk failure
  reasons are reduced to counts because validation messages can echo input.
- **Identifiers:** document ids are identifiers, not content. Each is cut to 128
  characters, and JSON encoding keeps a hostile id from forging extra log lines.

**Reads (documented choice).** Mutations and every refusal are always recorded.
Successful `query` and `reconcile` calls are high volume and not changes, so they
are recorded as request-level summaries (no ids, no query text) with probability
`SEARCH_AUDIT_READ_SAMPLE_RATE`, default `0` (off). Set `0.01` for 1 %, or `1` for
all. A read that fails or is refused is always recorded.

| Variable | Default | Meaning |
| --- | --- | --- |
| `SEARCH_AUDIT_ENABLED` | `true` | `false` stops the audit lines (request ids stay) |
| `SEARCH_AUDIT_READ_SAMPLE_RATE` | `0` | fraction of successful reads logged, `0` to `1` |
| `SEARCH_AUDIT_MAX_DOCUMENT_IDS` | `100` | ids listed per event; a bulk of 500 lists the first 100 and `document_count` 500 |

The audit trail never fails a request: an error while writing is logged and
swallowed. It goes to stdout like any 12-factor log, so keep it by shipping the
container logs (the lines are filterable on `"event": "audit"`); the service does
not rotate or store it. `/health`, `/docs` and `/openapi.json` are not audited.

## Rate limiting

Every route under `/api/v1/search/*` is throttled (`/health`, `/docs` and
`/openapi.json` are not). It is **internal-network defense in depth**: it limits
the blast radius of a leaked token or a runaway loop in the monolith. It is not a
substitute for TLS or for the controls of the edge in front of the monolith.

Two budgets are counted per fixed window:

| Budget | Counted | Why |
| --- | --- | --- |
| per client IP (`SEARCH_RATE_LIMIT_IP_REQUESTS`) | every request, before authentication | throttles token guessing and floods, even without a valid token |
| per token (`SEARCH_RATE_LIMIT_TOKEN_REQUESTS`) | requests that pass authentication | one credential cannot exceed its share, from any address |

| Variable | Default | Meaning |
| --- | --- | --- |
| `SEARCH_RATE_LIMIT_ENABLED` | `true` | `false`/`0`/`off` disables both budgets |
| `SEARCH_RATE_LIMIT_WINDOW_SECONDS` | `60` | window length |
| `SEARCH_RATE_LIMIT_TOKEN_REQUESTS` | `3000` | requests per window per token (50/s sustained) |
| `SEARCH_RATE_LIMIT_IP_REQUESTS` | `6000` | requests per window per client address |

The defaults leave room for local Compose load tests and backfills (a bulk call
counts as one request, whatever its size) and stop a runaway loop within the
first minute. Tune them with environment variables; they are read per request.

Beyond the budget the answer is `429` with `Retry-After` (seconds until the
window ends, at least 1), `RateLimit-Limit`, `RateLimit-Remaining: 0` and
`RateLimit-Reset`, and a body of `{"code": "rate_limited", "message": "..."}`.
Waiting `Retry-After` seconds always works. A refused request does not consume
budget, and a request refused for authentication (`401`/`403`) does not spend the
token budget.

Things to know:

- The window is fixed, so a client can use up to twice its budget across a window
  boundary. Size the limits with that in mind.
- State is in process memory: it resets on restart and is per replica, which
  matches the single-instance SQLite deployment. Tracked keys are capped at
  10,000, so random tokens or addresses cannot grow memory.
- The client address is the socket peer. `X-Forwarded-For` is **not** trusted,
  because anyone could forge it. Behind a reverse proxy every request therefore
  shares the proxy's address; the per-token budget is what tells callers apart,
  and the address budget should be sized for the proxy's total traffic.
- Token identities are SHA-256 digests; the secret is never stored or logged.

## Authentication: scoped service tokens

The service authenticates the monolith with shared secrets from the
environment. This **extends the monolith's existing service-to-service secret
model** (a bearer secret per internal service, as for the OCR ACL); it is not an
IAM redesign, and there is no OIDC or JWT. The service still evaluates no
document permissions.

| Variable | Scope | Routes |
| --- | --- | --- |
| `SEARCH_SERVICE_READ_TOKEN` | `search:read` | `GET /api/v1/search/query` |
| `SEARCH_SERVICE_WRITE_TOKEN` | `search:write` | `POST /index`, `POST /index/bulk`, `POST /events`, `GET /reconcile`, `DELETE /index/{id}` |
| `SEARCH_SERVICE_TOKEN` | both | everything, as before (single-secret mode) |

- A secret grants only the scopes of the variable it is in: a read secret on a
  write route is `403`, and a write secret on query is `403`.
- Each variable takes a comma-separated list, so an old and a new secret can be
  accepted together while a rotation is in progress.
- `/health` is public. `401` always carries `WWW-Authenticate: Bearer
  realm="search-service"`; `503` means only that no secret is configured for the
  scope.
- Secrets are compared in constant time and never appear in logs or errors.

Step by step rotation (dual-accept window or coordinated restart) is in
[`docs/token-rotation.md`](docs/token-rotation.md); the decision and the
alternatives are in [ADR 0003](docs/adr/0003-service-token-scopes.md).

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

## Bulk indexing

`POST /api/v1/search/index/bulk` upserts a batch of documents in one request,
for the backfill and for re-sync. Each item has the same shape and semantics as
the `POST /api/v1/search/index` payload.

```bash
curl -X POST -H "Authorization: Bearer $SEARCH_SERVICE_TOKEN" \
  -H "Content-Type: application/json" \
  http://localhost:8002/api/v1/search/index/bulk \
  -d '{"documents": [
        {"document_id": "1", "title": "Contrato", "content": "..."},
        {"document_id": "2", "title": "", "content": "..."}
      ]}'
```

```json
{
  "total": 2, "indexed": 1, "failed": 1,
  "results": [
    {"index": 0, "document_id": "1", "status": "indexed", "reason": null},
    {"index": 1, "document_id": "2", "status": "failed",
     "reason": "title: String should have at least 1 character"}
  ]
}
```

- **Per-item results**: `results` has one entry per item, in request order
  (`index` is the zero-based position). `status` is `indexed` or `failed`;
  `reason` says why, without echoing the submitted values.
- **Partial failure**: an invalid item (or a storage error on one item) is
  reported as `failed` and the remaining items are still written. The response
  is `200` whenever the batch was processed, so check `failed`, not only the
  status code.
- **Idempotent**: items are upserted by `document_id` exactly like the single
  endpoint, so re-sending the same batch, or retrying one after a timeout,
  leaves the index in the same state. If a `document_id` appears twice in one
  batch the last occurrence wins.
- **Transactional**: the batch is written in a single transaction with one
  savepoint per item. A failed item is rolled back on its own; an unexpected
  server error rolls back the whole batch, and nothing is partially visible.
- **Limits**: an empty `documents` list is rejected with `422`. More items than
  `SEARCH_BULK_MAX_ITEMS`, or a body larger than `SEARCH_BULK_MAX_BYTES`, is
  rejected with `413` (`batch_too_large` / `payload_too_large`) before anything
  is written; the byte limit also cuts off chunked uploads without
  `Content-Length`.
- **Throughput**: one 500-document batch took 17 ms against 229 ms for 500
  single upserts on the same machine (about 13x) at repository level, before
  HTTP round-trips are counted.

| Variable | Default | Meaning |
| --- | --- | --- |
| `SEARCH_BULK_MAX_ITEMS` | `500` | maximum documents per batch |
| `SEARCH_BULK_MAX_BYTES` | `10485760` | maximum request body size in bytes (10 MiB) |

Both must be positive integers; an invalid value stops the service at startup.
Clients should size batches under both limits (the monolith backfill uses pages
of 100 documents).

## Live sync (change events and reconcile)

The monolith keeps the projection fresh by sending one event per Paperless
change; if events are lost it asks the service what it knows and repairs the
difference. The decision, the alternatives and how it respects "extend IAM,
don't redesign" are in
[`docs/adr/0002-live-sync-change-receiver.md`](docs/adr/0002-live-sync-change-receiver.md).
Both endpoints need the `search:write` scope (see
[Authentication](#authentication-scoped-service-tokens)); the service evaluates
no permissions and `owner_id` stays plain data.

### `POST /api/v1/search/events`

```json
{
  "event_id": "7f0c...",
  "type": "document.updated",
  "document_id": "42",
  "version": "2026-01-04T12:00:00Z",
  "document": {"document_id": "42", "title": "Contrato", "content": "..."}
}
```

- `type` is `document.created`, `document.updated` or `document.deleted`.
  Created and updated are both upserts and carry the full `document` (the same
  payload as `POST /index`); a delete carries no document.
- `version` is the instant of the change in Paperless (the document `modified`;
  the deletion time for a delete). It is compared as an instant, so time zones
  do not matter, and a value without an offset is read as UTC. If
  `document.modified` is also sent it must be the same instant, otherwise the
  event is a `422`.
- The response is always `200` for a well-formed event:
  `{"event_id", "document_id", "type", "result": "applied" | "ignored", "reason"}`.

**Idempotency and ordering.** An event is applied only when its `version` is
newer than what the service holds for that document, so:

| Situation | Result |
| --- | --- |
| first delivery | `applied` |
| same event delivered again (retry) | `ignored` / `stale_version`, index unchanged |
| older update delivered after a newer one | `ignored` / `stale_version` |
| update older than a delete, delivered after it | `ignored`: a tombstone keeps the document deleted |
| update newer than a delete | `applied`: the document is re-created and the tombstone cleared |
| delete of a document the service never saw | `applied`: records a tombstone so an older create cannot land later |

The monolith should treat `applied` and `ignored` alike as acknowledged and
retry only on network errors and `5xx`. Equal versions count as the same change.

**Deletes.** `document.deleted` removes the projection and its search entry and
stores a tombstone (`document_id`, `version`). Tombstones are tiny and kept; they
show up in the reconcile listing as `deleted: true`. They coexist with the older
endpoints: `POST /index` and `POST /index/bulk` remain unconditional upserts
(the backfill reads the live state) and clear a tombstone, and
`DELETE /index/{id}` remains the rollback primitive (hard delete, no tombstone),
so backfill rollback manifests keep working.

### `GET /api/v1/search/reconcile`

Answers "what did I miss?": every known `document_id` ordered by id, with its
`version`, `updated_at` and `deleted` flag, paged with a cursor.

```bash
curl -H "Authorization: Bearer $SEARCH_SERVICE_TOKEN" \
  "http://localhost:8002/api/v1/search/reconcile?limit=500"
# -> {"items": [{"document_id": "1", "version": "2026-01-01T10:00:00+00:00",
#                "updated_at": "2026-01-01T10:00:01Z", "deleted": false}, ...],
#     "next_after": "500"}
# next page: ...&after=500   (stop when next_after is null)
```

`limit` is `1..1000` (default 500); `include_deleted=false` hides tombstones. The
cursor is the last `document_id` returned, so the walk stays correct while
documents are added or removed between pages. Diff it against Paperless: ids
Paperless has that the listing lacks (or lists as deleted, or with an older
`version`) need a created/updated event or a backfill; live ids Paperless no
longer has need a delete event.

### Try the contract with a fake monolith

[`tests/live_sync_scenario.py`](tests/live_sync_scenario.py) plays the monolith:
create, update, delete, redelivery, out-of-order delivery, re-creation, and a
reconcile that repairs changes made while "offline". It needs only the standard
library and uses a fresh id prefix per run, so it can be repeated:

```bash
python tests/live_sync_scenario.py --base-url http://localhost:8002 \
  --token "$SEARCH_SERVICE_TOKEN"   # exit code 0 = the contract holds
```

The test suite runs the same scenario in-process and against a real uvicorn
socket (`tests/test_live_sync_scenario.py`).

## Query contract

`GET /api/v1/search/query` accepts the free-text `q` plus optional filters.
Every parameter, default and enum is declared in `openapi.yaml` (generated from
the app, see [API contract](#api-contract-openapi)) and pinned by the contract
tests in `tests/test_openapi_contract.py`.

| Parameter | Default | Meaning |
| --- | --- | --- |
| `q` (required) | — | free-text terms; case- and accent-insensitive word prefixes over title, content, tag names, correspondent and document type (title only when `title_only=true`) |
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

### Relevance ranking

The index is a SQLite FTS5 table inside the service database (decision and
alternatives in [`docs/adr/0001-search-engine-fts5.md`](docs/adr/0001-search-engine-fts5.md)).

- A document matches when it contains **any** query term; each term matches
  word **prefixes** (`fatur` finds `fatura`, `tura` does not), ignoring case and
  accents (`industria` finds `Indústria`). Query text is never parsed as FTS
  syntax, so quotes, `*`, `AND` or `title:` are plain words.
- Results are ranked by BM25: rare terms outrank common ones, documents
  matching more terms come first, and a match in the title (weight 10), tags
  (5), correspondent or document type (3) counts more than one in the content
  (1). `score` is the positive BM25 value, higher is better.
- Query latency before and after, with the benchmark to reproduce it, is in
  [`docs/search-latency.md`](docs/search-latency.md).
- Concurrent query + backfill load profile, baseline numbers and the smoke job
  are in [`docs/load-testing.md`](docs/load-testing.md); why storage calls run in
  a thread pool (`SEARCH_DB_WORKERS`, default 2) with WAL enabled is in
  [ADR 0004](docs/adr/0004-offload-sqlite-io-from-the-event-loop.md).

### Highlighting

Each result tells the UI where the query matched, so no client-side matching
is needed:

| Field | Meaning |
| --- | --- |
| `highlights.title`, `highlights.snippet` | lists of `{start, end}` half-open ranges into the returned `title` / `snippet`, in Unicode code points |
| `title_html`, `snippet_html` | the same text HTML-escaped, with each match wrapped in `<em>…</em>` |
| `matched_fields` | where the query hit: `title`, `content`, `tags`, `correspondent`, `document_type` |

`title_html` and `snippet_html` are safe to assign to `innerHTML`: every
character of the text is escaped and `<em>` / `</em>` are the only tags
present. The plain `title` and `snippet` remain raw text and must be rendered
as text. Ranges count code points (like Python); JavaScript `String` indexes
count UTF-16 units, so prefer the `*_html` fields unless the text is known to
have no characters outside the Basic Multilingual Plane. With
`title_only=true` the snippet is the title. A hit matched only in tags,
correspondent or document type has empty ranges.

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

## Continuous integration

Every push and merge request runs the GitLab pipeline in
[`.gitlab-ci.yml`](.gitlab-ci.yml): lint (`ruff`), strict type-check (`mypy`),
the test suite (`pytest`), and the Docker build with a health smoke test.
Merge requests are merged only with a green pipeline. The stages, the merge
rule and how to reproduce each job locally (`make check`, `make test`) are in
[`docs/ci.md`](docs/ci.md).

## Standalone Compose

The repository ships its own hardened Compose file, so the service runs and is
testable without the monolith.

```bash
cp .env.example .env          # then replace the two secrets, e.g. openssl rand -hex 32
docker compose up -d --build
docker compose ps             # wait for (healthy)
```

`.env.example` is complete for a standalone run: the required read and write
secrets, the database path, the log level and every limit, with the optional
settings commented at their defaults (a test keeps the file, the Compose
environment and the code from drifting apart). The service is internal: nothing
is published on the host, and it answers other containers on the `backend`
network at `http://search-service:8002`. State lives in the `searchdata` volume
(mounted at `/data`), which survives `docker compose down`; `down -v` deletes it.

What the container is hardened with:

| Setting | Value |
| --- | --- |
| user | non-root, uid 10002 (from the image) |
| root filesystem | `read_only: true`; only `/data` (volume) and a 64 MiB `noexec,nosuid,nodev` tmpfs on `/tmp` are writable |
| privileges | `cap_drop: [ALL]`, `no-new-privileges`, `init: true` |
| resources | 1 CPU, 512 MiB, 256 processes (`SEARCH_SERVICE_CPUS`, `SEARCH_SERVICE_MEMORY_LIMIT`) |
| lifecycle | `restart: unless-stopped`, 20 s stop grace period, a `/health` healthcheck |
| network | `backend` is `internal: true`: no outbound access, no host access |
| logs | `json-file`, 5 files of 10 MiB: they carry the [audit trail](#audit-log) |

**Debugging from the host.** An internal network cannot publish ports, so a
second override adds one on the loopback interface only:

```bash
docker compose -f docker-compose.yml -f docker-compose.debug.yml up -d
curl http://127.0.0.1:8002/health      # SEARCH_SERVICE_DEBUG_PORT changes the port
```

Do not use it in production and never bind it to `0.0.0.0`.

`make compose-check` (and the CI `compose-config` job) validates both files with
`docker compose --env-file .env.example config`.

### Layering over the monolith's Compose file

The service, network and volume names (`search-service`, `backend`, `searchdata`)
are the ones the monolith's `docker-compose.modernized.yml` uses, so this file can
replace its `search-service` definition without a second source of truth for the
tokens or the data volume. From the monolith's `docker/` directory:

```bash
export COMPOSE_PROJECT_NAME=paperless_capstone              # the monolith's project name
export SEARCH_SERVICE_BUILD_CONTEXT=../../paperless-search-service
export SEARCH_BACKEND_INTERNAL=false                        # leave other services' network access alone
docker compose --env-file ../.env \
  -f docker-compose.modernized.yml \
  -f ../../paperless-search-service/docker-compose.yml up -d
```

- **One `.env`.** Compose merges the files in order, so the hardening, limits and
  healthcheck of this file win for `search-service` while the rest of the stack is
  untouched. Put `SEARCH_SERVICE_READ_TOKEN` and `SEARCH_SERVICE_WRITE_TOKEN` in
  the monolith's `.env`, next to the `SEARCH_SERVICE_TOKEN` its clients still send
  (it stays accepted, see the [rotation runbook](docs/token-rotation.md)); drop it
  once they use the scoped secrets.
- **Same volume.** `searchdata` keeps its name, so existing data is reused as long
  as `COMPOSE_PROJECT_NAME` is unchanged. The last `-f` file also sets the project
  `name`, which is why the variable must be exported.
- **Relative paths** resolve against the first file's directory, hence the
  `SEARCH_SERVICE_BUILD_CONTEXT` override. The image tag becomes
  `paperless-search-service:local` (set `SEARCH_SERVICE_IMAGE` to keep another).
- **Longer term**, the monolith can delete its own `search-service`, `backend` and
  `searchdata` blocks and use Compose's `include:` with this file instead (the
  same variables apply); then this repository is the only definition.

Both forms were checked with `docker compose config` against a copy of the
monolith's file; the standalone file was also started and exercised for real
(healthy, scoped tokens, data kept across a restart, read-only root filesystem).

### Without Compose

```bash
docker build -t paperless-search-service:local .
docker run --rm \
  -e SEARCH_SERVICE_READ_TOKEN=change-me-read \
  -e SEARCH_SERVICE_WRITE_TOKEN=change-me-write \
  -e SEARCH_SERVICE_DB_PATH=/data/search.db \
  -v paperless-search-data:/data \
  paperless-search-service:local
```

Execute `make test` para validar autenticação, OpenAPI e persistência no Python
3.12 (a mesma verificação roda na pipeline; veja [`docs/ci.md`](docs/ci.md)). A integração da SPA/Gateway do Paperless com esses endpoints ainda
pertence à fase 2 e fica no repositório `capstone-paperless-ngx`.

## End-to-end scenario (`make e2e`)

`make e2e` is the reproducible proof that the contract between the monolith and
this service holds, with no monolith needed. It needs only Docker with the
Compose plugin:

```bash
make e2e                       # about 10 s once the image is built
E2E_EVIDENCE_DIR=/tmp/ev make e2e   # write the report elsewhere
```

`scripts/e2e.sh` builds the image, starts the hardened Compose service under its
own project name (`paperless_search_e2e`, random tokens, nothing published on the
host), runs [`scripts/e2e.py`](scripts/e2e.py) from a client container on the
same network, copies the report out, and always removes the containers and the
volume. The exit code is `0` when every check passed, `1` when a check failed
and `2` when the service did not come up, so it can gate a pipeline.

What the scenario plays, as the monolith would, with the scoped read and write
tokens:

| Step | What is asserted |
| --- | --- |
| contract | `/health` is public; `401` without or with a wrong token; `403` when a read token writes or a write token reads |
| backfill | a bulk seed of Paperless-like documents reports an invalid item as `failed` without rejecting the rest; re-seeding is idempotent |
| query | text, accent-insensitive prefixes, tag filters (`all`/`any`, by name and id), correspondent, document type, created range, `title_only`, ranking, pagination with a stable `total`; filters only narrow |
| live sync | a simulated monolith client ([`tests/live_sync_scenario.py`](tests/live_sync_scenario.py)) sends create, update and delete events: the new text is searchable and the old one is not, redelivered and out-of-order events are ignored, a stale update does not resurrect a deleted document, and reconcile repairs what was missed offline |
| rollback | `DELETE /api/v1/search/index/{id}` removes the projection (204), a repeat is `404` and changes nothing, re-indexing restores it |
| cleanup | nothing the run created is left behind |

The report goes to [`docs/evidence/`](docs/evidence/): `e2e-report.md` (the
table above with timings, for the final report) and `e2e-report.json`. It holds
no tokens and no document text. The CI `e2e` job runs the same target on every
pipeline and keeps `evidence/` as an artifact for four weeks.

**For the capstone demo** it proves, against the real container and over HTTP,
that a document the monolith indexes after an upload becomes visible through the
query contract the UI uses, that an edit replaces what is findable, that a
deletion makes it disappear for good (even if an old event arrives late), that a
projection can be rolled back and restored, and that a monolith that missed
events can converge with reconcile. It does not start Paperless itself: the
upload is represented by the events the monolith sends, which is the part this
repository owns. Because the driver talks only HTTP, the same checks run against
any instance: `python scripts/e2e.py --base-url ... --read-token ...
--write-token ...`.

**From the monolith.** The scenario needs this repository's checkout next to the
monolith's, so its `make services-test` can call it with:

```make
services-test:
	$(MAKE) -C ../paperless-search-service e2e
```

A broken contract (a filter that stops narrowing, a delete that leaves the
document searchable, a scope that is not enforced) turns that target red.
`tests/test_e2e_script.py` plays the same driver against an in-process server in
`make unit`, so it cannot silently drift from the API.

## Laboratório 7 — idempotência e rollback

A atividade em grupo usa `document_id` como chave idempotente de upsert e o
endpoint `DELETE /api/v1/search/index/{document_id}` para reversão controlada
de projeções. A remoção retorna 204 sem corpo; uma repetição retorna 404 e não
afeta documentos, OCR ou metadados autoritativos do Paperless.
