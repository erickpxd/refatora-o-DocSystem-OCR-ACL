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

COPY services/ocr-service/requirements.txt ./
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
    ghostscript \
    libjpeg62-turbo \
    zlib1g \
    curl \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -u 10001 -m -s /bin/bash appuser

WORKDIR /app

COPY --from=builder --chown=appuser:appuser /root/.local /home/appuser/.local
COPY --chown=appuser:appuser services/ocr-service/src /app/src

USER appuser

EXPOSE 8001

HEALTHCHECK --interval=10s --timeout=3s --retries=5 --start-period=5s \
    CMD curl -fsS http://localhost:8001/api/v1/ocr/health || exit 1

CMD ["uvicorn", "ocr_service.main:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "2"]
