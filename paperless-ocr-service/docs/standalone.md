# Running standalone with Docker Compose

`docker-compose.yml` runs this service alone, from the local `Dockerfile`, for demos and local
use. It does not need the monolith (`capstone-paperless-ngx`); inside the monolith stack the
service is wired by that repository's own overlay.

```bash
cp .env.example .env     # set OCR_SERVICE_TOKEN; any other variable can be overridden here too
docker compose up --build -d
docker compose ps        # (healthy) once the image's healthcheck passes
docker compose down
```

`env_file` reads `.env.example` first (the defaults) and then `.env` if it exists. The variables
are documented in `.env.example`: token, languages, upload limit, pages, timeout, rate limit,
log level, OCR quality, workers and OpenTelemetry. There is no engine switch (Tesseract is the
only engine) and `/metrics` has no toggle (always on, Bearer token required).

## Network and the debug port

The service sits on the `ocr` network, declared `internal: true`: no route to the outside and
no published port. Other containers on that network call `http://ocr-service:8001`. To reach it
from the host, add the override, which publishes it on `127.0.0.1` only (default port 8001,
`OCR_DEBUG_PORT` to change) and switches the network's `internal` flag off, because Docker cannot
publish ports of an internal network:

```bash
docker compose -f docker-compose.yml -f docker-compose.debug.yml up -d
```

## Hardening

| Setting | Why |
| --- | --- |
| user `appuser` (uid 10001) | set in the `Dockerfile`; nothing runs as root |
| `read_only: true` | the root filesystem cannot be written; only the tmpfs below can |
| `cap_drop: ALL`, `no-new-privileges` | the service binds 8001 and needs no capability |
| `pids_limit: 256` | bounds runaway process creation (Tesseract, Poppler) |
| `cpus: 2.0`, `mem_limit: 3g`, `memswap_limit: 3g` | see sizing below; no swap, so an overrun is killed, not thrashed |
| `restart: unless-stopped` | comes back after a crash or a host reboot |

## Temporary files under `read_only`

PDFs are rendered by pdf2image, which writes the PDF and Poppler's page output to the temporary
directory, and Tesseract and the searchable-PDF step use it too. The Prometheus multiprocess
files (`PROMETHEUS_MULTIPROC_DIR=/tmp/prometheus`) share the two workers' metrics. Everything
goes under `/tmp`, so that is the only writable path: a tmpfs of 768 MiB owned by uid 10001.
Nothing else is written (no volumes needed, nothing persists), and `/tmp` is emptied when the
container stops. The container's start command creates `/tmp/prometheus` itself, since the tmpfs
hides the one the image built.

Sizing the tmpfs: pdf2image writes every rendered page as an uncompressed PPM, about 12 MB per
A4 page at the default 200 dpi, so a document at `OCR_SERVICE_MAX_PAGES=50` needs up to about
600 MB, and each worker that is recognising a document needs its own. 768 MiB covers one such
document with room for the rest; for two at once (the default 2 workers) raise `size=` to about
1.4g. tmpfs counts against the container's memory limit, so raise `mem_limit` along with it.
Lower `OCR_PDF_RENDER_DPI` shrinks both (it is quadratic: 150 dpi is 56%).

## CPU and memory sizing

OCR is CPU-bound. Each worker recognises one document at a time (`OCR_WORKER_CONCURRENCY=1`) and
the image runs 2 workers (`OCR_SERVICE_WORKERS`), so concurrency equals the workers and the
useful CPU is about `OCR_SERVICE_WORKERS x OCR_PAGE_PARALLELISM`. Defaults: 2 CPUs, 2 workers.
Measured on this setup: an idle service uses about 135 MiB, and one 50-page A4 PDF at 200 dpi
peaked at about 1.5 GiB of container memory. Two such documents at once need about 3 GiB, which
is the `mem_limit`; a smaller limit gets the container OOM-killed on a burst of maximum-size
documents (typical documents use far less). `docs/BENCHMARK.md` and `docs/e2e-and-load.md` have
the latency under load.

- More throughput: raise `cpus` and `OCR_SERVICE_WORKERS` together (one worker per CPU as a
  start), and `mem_limit` by about 1.5 GiB per added worker for maximum-size documents.
- Larger or higher-resolution documents (`OCR_PDF_RENDER_DPI`, `OCR_SERVICE_MAX_PAGES`): more
  memory and tmpfs, not more CPU.
- Fewer CPUs than workers makes latency worse, not throughput better (Tesseract's threads spin).
