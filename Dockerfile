FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH="/app/src"

WORKDIR /app

COPY services/search-service/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY services/search-service/src /app/src

RUN useradd -u 10002 -m -s /bin/bash appuser
RUN mkdir -p /data && chown appuser:appuser /data
USER appuser

EXPOSE 8002

HEALTHCHECK --interval=10s --timeout=3s --retries=5 --start-period=5s \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://localhost:8002/health', timeout=2)" || exit 1

CMD ["uvicorn", "search_service.main:app", "--host", "0.0.0.0", "--port", "8002"]
