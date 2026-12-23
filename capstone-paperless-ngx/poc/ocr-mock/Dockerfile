FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY poc/ocr-mock/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --requirement requirements.txt

COPY poc/ocr-mock/src/ocr_mock ./ocr_mock

USER 65532:65532

EXPOSE 8001

CMD ["uvicorn", "ocr_mock.main:app", "--host", "0.0.0.0", "--port", "8001"]

