FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 bff \
    && install -d -o bff /data
COPY app.py security.py receipts.py upstreams.py openapi.yaml ./bff/
USER bff
EXPOSE 8003
CMD ["uvicorn", "bff.app:app", "--host", "0.0.0.0", "--port", "8003", "--no-access-log", "--no-proxy-headers"]
