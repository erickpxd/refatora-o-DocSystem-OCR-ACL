FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FASTEMBED_CACHE_PATH=/models
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Pré-baixa o modelo de embeddings no build (imagem imutável; sem download em runtime)
ARG EMBEDDING_PROVIDER=fastembed
ARG EMBEDDING_MODEL=sentence-transformers/paraphrase-multilingual-mpnet-base-v2
RUN if [ "$EMBEDDING_PROVIDER" = "fastembed" ]; then \
      python -c "from fastembed import TextEmbedding; TextEmbedding(model_name='$EMBEDDING_MODEL')"; fi

COPY . .

EXPOSE 8000
CMD ["uvicorn", "search_service.api:app", "--host", "0.0.0.0", "--port", "8000"]

