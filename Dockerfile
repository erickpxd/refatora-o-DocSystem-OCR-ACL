# =============================================================================
# Stage 1: Build & Python Wheels
# =============================================================================
FROM python:3.12-slim-bookworm AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libffi-dev \
    libjpeg-dev \
    zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir --user -r requirements.txt

# =============================================================================
# Stage 2: Final Runtime Image
# =============================================================================
FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/home/appuser/.local/bin:$PATH" \
    PYTHONPATH="/app/src" \
    TESSDATA_PREFIX="/usr/share/tesseract-ocr/5/tessdata"

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-por \
    tesseract-ocr-eng \
    tesseract-ocr-osd \
    poppler-utils \
    libjpeg62-turbo \
    zlib1g \
    curl \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -u 10001 -m -s /bin/bash appuser

# The two uvicorn workers share their Prometheus values through files here, so a
# scrape of /metrics sees both. Created and emptied at every start (see CMD), so a tmpfs
# mounted over /tmp (read-only root filesystem) works.
ENV PROMETHEUS_MULTIPROC_DIR=/tmp/prometheus
RUN mkdir "$PROMETHEUS_MULTIPROC_DIR" && chown appuser:appuser "$PROMETHEUS_MULTIPROC_DIR"

WORKDIR /app

COPY --from=builder --chown=appuser:appuser /root/.local /home/appuser/.local
COPY --chown=appuser:appuser src /app/src

USER appuser

EXPOSE 8001

HEALTHCHECK --interval=10s --timeout=3s --retries=5 --start-period=5s \
    CMD curl -fsS http://localhost:8001/api/v1/ocr/health || exit 1

# OCR_SERVICE_WORKERS (default 2) sets the uvicorn worker processes. A worker recognises one
# document at a time (OCR_WORKER_CONCURRENCY, default 1; the OCR runs in a thread so the worker
# still answers health checks meanwhile), so the workers are the service's concurrency (see
# docs/BENCHMARK.md and docs/e2e-and-load.md). Every limit that is "per worker process" (rate
# limit budgets) scales with it.
ENV OCR_SERVICE_WORKERS=2

# Tesseract starts one OpenMP thread per core of the HOST, however small the container's
# CPU quota, and the threads spin: with 2 CPUs that cost 20-25% latency, and with 4 workers
# on 4 CPUs it halved throughput (docs/BENCHMARK.md). One thread per Tesseract process; the
# parallelism comes from the workers and from OCR_PAGE_PARALLELISM instead.
ENV OMP_THREAD_LIMIT=1

CMD ["sh", "-c", "mkdir -p \"$PROMETHEUS_MULTIPROC_DIR\" && rm -rf \"$PROMETHEUS_MULTIPROC_DIR\"/* && exec uvicorn ocr_service.main:app --host 0.0.0.0 --port 8001 --workers \"$OCR_SERVICE_WORKERS\" --no-access-log"]
