# OCR Service

[![pipeline](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/badges/develop/pipeline.svg)](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/-/pipelines)

Microsserviço FastAPI/Tesseract independente. Aceita PDF, PNG, JPEG e TIFF em
`POST /api/v1/ocr/process`, exige Bearer token e contrato `1.0` e retorna texto,
metadados, checksums e, quando solicitado, PDF pesquisável.

- Swagger UI: `/docs` (open, like `/openapi.json` and the health endpoints; ReDoc is disabled)
- OpenAPI: `/openapi.json` (static copy: [`openapi.yaml`](openapi.yaml))
- Saúde: `/api/v1/ocr/health`
- Imagem: construída pelo `Dockerfile` deste diretório

## Execução independente

Standalone quickstart (Docker Compose, no monolith needed):

```bash
cp .env.example .env            # then set OCR_SERVICE_TOKEN in .env
docker compose up --build -d    # builds the local Dockerfile; waits for the healthcheck
docker compose ps               # STATUS: Up ... (healthy)
```

The service is hardened (read-only root filesystem, `cap_drop: ALL`, 2 CPUs / 3 GiB, non-root,
`restart: unless-stopped`) and reachable on the internal `ocr` network only, as
`http://ocr-service:8001`. To call it from the host while debugging, publish it on loopback:

```bash
docker compose -f docker-compose.yml -f docker-compose.debug.yml up -d
curl http://127.0.0.1:8001/api/v1/ocr/health
```

Sizing, the tmpfs for pdf2image temp files and what to change for bigger documents:
[`docs/standalone.md`](docs/standalone.md). Inside the monolith stack the service is wired by
the monolith's own Compose overlay (`make modernized-up` in `capstone-paperless-ngx`), not by this file.

Without Compose:

```bash
docker build -t paperless-ocr-service:local .
docker run --rm -p 8001:8001 \
  -e OCR_SERVICE_TOKEN=change-me-local \
  paperless-ocr-service:local
```

Execute `make test` para construir o runtime e rodar a suíte no Python 3.12, com o Tesseract
real e um piso de cobertura de 95% (`fail_under` em `pyproject.toml`; ver [`docs/ci.md`](docs/ci.md)).
A configuração local está em `.env.example`; nenhum segredo deve ser
versionado.

Repositório: `paperless-ocr-service`. A orquestração com Paperless/ACL fica no
repositório `capstone-paperless-ngx`.

## Continuous integration

GitLab CI runs `ruff`, `mypy --strict`, `hadolint`, then builds the production
image, smoke-tests it (`HEALTHCHECK`, `/health`, auth) and runs the suite in
`Dockerfile.test`. A red pipeline blocks the merge. Stages, local equivalents
(`make lint`, `make typecheck`, `make smoke`, `make test`) and the merge rule are
in [`docs/ci.md`](docs/ci.md).

## End-to-end and load tests

`make e2e` runs the monolith's ACL client against this service built from the current
checkout, with nothing but this repository (the client is a vendored snapshot in `e2e/vendor`,
refreshed with `make e2e-sync`): the monolith's 13 interop scenarios plus 6 of this repository's
(request ids found in the service log, the rate limit as the ACL sees it, a scanned PDF, a
multi-frame TIFF, concurrent clients). `make load` sends concurrent OCR requests to the image limited to 2 CPUs and 2 workers
and checks that nothing errors, that `/health` keeps answering while the workers are busy, that no
worker crashed and that the metrics counted every request; it records p50/p95 and CPU/memory
(`docs/loadtest/` has a baseline). Both exit non-zero on failure and run in CI (`e2e` on merge
requests, `load` scheduled or by hand). Details: [`docs/e2e-and-load.md`](docs/e2e-and-load.md).

## End-to-end evidence with the Paperless UI

The full path (Paperless upload, the ACL, this service, results in the monolith)
and the fallback when this service is down were run against the real
`make modernized-up` stack. The scenario, the throwaway-stack recipe and the
captured run live in the monolith repository:
`capstone-paperless-ngx/docs/e2e-evidence.md` and
`capstone-paperless-ngx/docs/evidence/e2e-ocr-service.txt`. To repeat it:

```bash
cd ../capstone-paperless-ngx
# .env with OCR_ACL_ENABLED=true, then:
make modernized-up && make e2e-ocr-evidence
```

## Upload limits

`OCR_SERVICE_MAX_UPLOAD_BYTES` (default 15 MiB, `.env.example`) is enforced
**while the body streams in**, not after it is spooled: a `Content-Length` above
the limit plus 64 KiB of multipart framing gets `413 payload_too_large` without
reading the body, and a chunked upload is cut off the moment it crosses the cap.
Authentication runs first, and the exact check on the file part and the
file-vs-`options` MIME cross-check (`400 mime_type_mismatch`) stay in the route.
Choice and alternatives (uvicorn, a proxy) in
[ADR 0002](docs/adr/0002-upload-limit-at-the-edge.md); behind a reverse proxy,
also set its body limit slightly above the service's (e.g. nginx
`client_max_body_size 16m;`). Ghostscript was removed from the image, since
nothing uses it.

## Rate limiting

`POST` on the process endpoints is limited per token and per client IP (fixed
windows; defaults 120 and 240 per 60 s, `OCR_RATE_LIMIT_*` in `.env.example`).
Over the limit the answer is `429 rate_limited` with `Retry-After`, without
reading the upload; health and the docs are never limited. It is defense in depth
on the internal network, not a perimeter, and the budgets are **per worker
process** (the image runs 2 workers, so the service-wide ceiling is up to twice
the configured value). The monolith's ACL retries a `429` and then falls back to
the legacy parser. Design, sizing and trade-offs:
[ADR 0003](docs/adr/0003-rate-limiting.md).

## Logging and request ids

Every line on stdout is JSON, including uvicorn's. Each HTTP request, whatever
its outcome (`200`, `401`, `413`, `429`, `404`), writes one `http.access` event
with `method`, `path` (never the query string), `http_status`, `latency_ms`,
`request_id`, `client_ip` and `token_fp` (a 12-character fingerprint of the Bearer
credential, never the credential). A caller's `X-Request-ID` is honored when it is
1-128 printable ASCII characters; otherwise the service mints a UUID4. Either way
it is in every log line of the request and in the `X-Request-ID` response header,
so `unknown` never appears. The reasons live in `audit.auth_denied`,
`audit.rate_limited` and `ocr.request.failed`, which carry the same `request_id`:

```bash
docker compose logs ocr-service | jq -c 'select(.request_id == "<id>")'
```

Design and trade-offs: [ADR 0004](docs/adr/0004-request-ids-and-access-logs.md).

## Metrics

`GET /metrics` serves Prometheus text (Bearer token required): request count by
route and status, request and OCR duration histograms, pages processed, the
confidence distribution, engine errors by `error_code` and an engine
availability gauge. Labels are bounded (no request ids, filenames or document
ids) and the two workers are aggregated. Metric reference, a scrape job and
example alerts (error rate, p95 OCR latency, engine down):
[`docs/metrics.md`](docs/metrics.md).

## Tracing

OpenTelemetry traces over OTLP/HTTP, **off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is
set** (service name `ocr-service`, standard `OTEL_*` variables). A request is a
server span that continues the caller's W3C `traceparent`, with child spans for
parsing, page rendering, Tesseract per page and the searchable PDF, carrying page
count, language, MIME type and outcome. Spans and log lines share the
`X-Request-ID`/`request_id` and the trace id. Run it with Jaeger, span reference:
[`docs/tracing.md`](docs/tracing.md).

## OCR quality

Text quality, not just availability, is what Paperless users search on. Optional
preprocessing (resolution, deskew, grayscale, denoise, binarize), a layout mode that
keeps lines and reads columns in order, and the PDF render resolution are env flags,
**all off by default** (`OCR_PREPROCESS_*`, `OCR_TEXT_LAYOUT`, `OCR_PDF_RENDER_DPI`,
`OCR_TESSERACT_PSM`; see `.env.example`), so the default behaves as before. **Every frame
of a multi-frame TIFF is read** (one page per frame, within `OCR_SERVICE_MAX_PAGES`). The
searchable PDF is checked against its picture and has the scan's real page size. On the
synthetic corpus in `tests/fixtures/ocr` the settings take a skewed page from unreadable
to 100%, a 75 dpi page from 89% to 100%, a noisy JPEG from 31% to 99% and two columns from
64% to 100%, for about +0.8 s per A4 page. Results, screenshots and limits:
[`docs/ocr-quality.md`](docs/ocr-quality.md); decision and trade-offs:
[ADR 0005](docs/adr/0005-ocr-preprocessing-defaults.md).

## Performance

Benchmarked against the monolith's own parser (Paperless 3.2.1, OCRmyPDF + Tesseract) on the
same documents and the same CPU budget: [`docs/BENCHMARK.md`](docs/BENCHMARK.md) has the
method, the environment, the tables and the analysis. Version 1.0.0 was slower than the legacy
parser on multi-page scans (it read every page twice and one at a time); **1.1.0 recognises the
text and the searchable PDF in one Tesseract run, reads the pages of a document in parallel and
sets `OMP_THREAD_LIMIT=1`**, and at 2 CPUs is now 62-65% faster than the legacy parser on A4
scans (a 5-page scan in 7.6 s against 19.8 s), delivers 4.8x its throughput at 4 CPUs, and
fits the 30 s ACL timeout up to about 20-25 pages. The costs are about 40% more memory and a
costlier preprocessing profile. Settings that matter: **`OCR_SERVICE_WORKERS`** (concurrency: one
document per worker), **`OCR_PAGE_PARALLELISM`** (pages of one document at a time; `1` restores
the sequential 1.0.0 behaviour) and **`OMP_THREAD_LIMIT`**; keep workers x page parallelism
within the container's CPUs. `make benchmark` reruns it; [`CHANGELOG.md`](CHANGELOG.md) lists
the release.

## Security

Service-to-service authentication extends the monolith's shared-secret model (no
IAM redesign, see [ADR 0001](docs/adr/0001-service-authentication.md)): a Bearer
secret in `OCR_SERVICE_TOKEN`, constant-time comparison, fail closed (`503`
when unset). `401` carries the RFC 6750 `WWW-Authenticate` challenge, every
authentication failure and misconfiguration is written to the audit log
(`audit.auth_denied`; never the secret), and the secret can be rotated with no
downtime by listing `old,new` during the window. Runbook, audit fields and the
redaction policy: [`docs/token-rotation.md`](docs/token-rotation.md).

## API contract (OpenAPI)

The FastAPI app is the **single source of truth** for the OCR contract. Routes,
Pydantic models and `src/ocr_service/openapi.py` define `/openapi.json`, and
[`openapi.yaml`](openapi.yaml) is that same document rendered as a file. Never
edit the YAML by hand.

```bash
make openapi          # regenerate openapi.yaml from the app
make openapi-check    # fail if the committed file is stale
```

The spec documents what the service really does:

- both paths, `POST /api/v1/ocr/process` (production) and `POST /v1/ocr` (the
  OCR Mock's path), and both health endpoints, `/health` and `/api/v1/ocr/health`;
- the optional `OcrResult.metadata` extension (absent from the Mock's answers);
- every error code per status (`400`, `401`, `413`, `415`, `422`, `500
  engine_error`, `503`) as `application/problem+json`;
- the default limits: 15 MiB per upload (`OCR_SERVICE_MAX_UPLOAD_BYTES`) and 50
  PDF pages (`OCR_SERVICE_MAX_PAGES`; a PDF above it is a non-retryable `422 too_many_pages`);
- `servers` for the real service (`http://ocr-service:8001`), the Mock
  (`http://ocr-mock:8001`), local runs and a relative `/`.

`tests/test_openapi_contract.py` runs with `make test` (and therefore in CI):

- it **fails when `/openapi.json` drifts from `openapi.yaml`**, so a route,
  status, limit or schema cannot change without the file following;
- pinned literals notice a limit weakened or an error code dropped, which a
  blind `make openapi` would otherwise hide;
- real answers (success, health and every error code) are validated against the
  committed schemas with `jsonschema`.

The `capstone-paperless-ngx` repository vendors a copy at
`poc/contract/openapi.yaml`; its own test fails when that copy differs from this
file or when the OCR Mock stops fitting it. After changing the contract here,
run `make openapi`, commit the file and copy it there.

## Interop with the ACL client (cross-repo)

The suite above proves the service against its own contract. The *consumer* side
lives in `capstone-paperless-ngx`: `poc/tests/test_acl_ocr_service_interop.py`
runs the real `OcrAclClient` against this service over HTTP (no mocked
transport) and checks Bearer auth, `X-Contract-Version`, the `X-Request-ID` echo,
the `input_sha256` match, `application/json` vs `application/problem+json`, the
`metadata` extension and the retry classification (`401`, `400`, `413`, `415`,
`422` not retried; `500 engine_error` retried).

```bash
make interop     # builds this service, runs it in Docker, runs the ACL suite
# or, from the capstone repository:
make ocr-interop OCR_SERVICE_DIR=../paperless-ocr-service
```

It needs `capstone-paperless-ngx` checked out next to this repository (or
`CAPSTONE_DIR`). The capstone CI runs it on every pipeline; a captured run is in
`docs/evidence/acl-ocr-interop.txt` there. If you change a status code, an error
code or `retryable` here, this is the test that tells you the ACL still copes.

## Laboratório 7 — contratos HTTP

A atividade em grupo valida respostas positivas e negativas do OCR, incluindo
erro 500 controlado, autenticação e compatibilidade de contrato. Os testes usam
Pydantic para verificar `OcrResult` e `ErrorEnvelope`; execute `make test` para
rodar a suíte na mesma imagem Python 3.12 do serviço.
