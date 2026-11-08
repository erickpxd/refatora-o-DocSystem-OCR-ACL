"""Geração de embeddings para a busca semântica.

- `fastembed` (padrão): modelo multilíngue paraphrase-multilingual-mpnet-base-v2 (768 dims) via ONNX,
  sem PyTorch -> imagem leve e roda em CPU.
- `hash`: fallback determinístico e offline (hashing de tokens + trigramas de caracteres). Não é
  semanticamente rico, mas permite rodar a PoC sem baixar modelos.
O MESMO embedder é usado para os dois bancos, garantindo uma comparação justa.
"""
import hashlib
import logging
import math
import re
import unicodedata
from functools import lru_cache

from . import config

log = logging.getLogger(__name__)


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


class HashEmbedder:
    name = "hash"

    def __init__(self, dims: int):
        self.dims = dims

    def _vec(self, text: str):
        v = [0.0] * self.dims
        tokens = re.findall(r"\w+", _normalize(text))
        feats = tokens + [t[i:i + 3] for t in tokens if len(t) > 3 for i in range(len(t) - 2)]
        for f in feats:
            h = int(hashlib.md5(f.encode()).hexdigest(), 16)
            v[h % self.dims] += 1.0 if (h >> 8) & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed(self, texts):
        return [self._vec(t) for t in texts]


class FastEmbedder:
    name = "fastembed"

    def __init__(self, model: str):
        from fastembed import TextEmbedding  # import tardio: dependência opcional
        self.model = TextEmbedding(model_name=model)

    def embed(self, texts):
        return [list(map(float, v)) for v in self.model.embed(list(texts))]


@lru_cache(maxsize=1)
def get_embedder():
    if config.EMBEDDING_PROVIDER == "fastembed":
        try:
            emb = FastEmbedder(config.EMBEDDING_MODEL)
            log.info("Embedder: fastembed (%s)", config.EMBEDDING_MODEL)
            return emb
        except Exception as exc:  # pragma: no cover
            log.warning("fastembed indisponível (%s); usando HashEmbedder", exc)
    return HashEmbedder(config.EMBEDDING_DIMS)


def doc_text(doc: dict) -> str:
    """Texto usado para gerar o embedding de um documento."""
    title = doc.get("title") or ""
    dtype = doc.get("document_type") or ""
    tags = " ".join(doc.get("tags") or [])
    content = doc.get("content") or ""
    parts = [p for p in (title, dtype, tags, content) if p]
    return ". ".join(parts)

