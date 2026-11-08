"""Configuração via variáveis de ambiente (12-Factor App)."""
import os

SEARCH_BACKEND = os.getenv("SEARCH_BACKEND", "elasticsearch")  # elasticsearch | postgres
ES_URL = os.getenv("ES_URL", "http://localhost:9200")
ES_ALIAS = os.getenv("ES_ALIAS", "documents")
ES_INDEX = os.getenv("ES_INDEX", "documents_v1")
PG_DSN = os.getenv("PG_DSN", "postgresql://search:search@localhost:5432/search")
EMBEDDING_PROVIDER = os.getenv("EMBEDDING_PROVIDER", "fastembed")  # fastembed | hash
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "sentence-transformers/paraphrase-multilingual-mpnet-base-v2")
EMBEDDING_DIMS = int(os.getenv("EMBEDDING_DIMS", "768"))
DATASET_PATH = os.getenv("DATASET_PATH", "data/documents.json")

