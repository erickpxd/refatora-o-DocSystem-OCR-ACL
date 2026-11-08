"""Camada de aplicação: busca híbrida (RRF), sugestões e pipeline de indexação/reconciliação."""
import time

from . import config
from .backends.base import SearchBackend, SearchQuery
from .embeddings import doc_text, get_embedder

RRF_K = 60


def make_backend(name: str = config.SEARCH_BACKEND) -> SearchBackend:
    if name == "elasticsearch":
        from .backends.elastic import ElasticBackend
        return ElasticBackend()
    if name == "postgres":
        from .backends.postgres import PostgresBackend
        return PostgresBackend()
    raise ValueError(f"backend desconhecido: {name}")


def rrf(*ranked_lists, k: int = RRF_K) -> list:
    """Reciprocal Rank Fusion — combina rankings sem precisar normalizar scores heterogêneos
    (BM25/ts_rank vs. similaridade de cosseno). Implementado na aplicação para ser idêntico
    nos dois backends (o RRF nativo do Elasticsearch exige licença paga em várias versões)."""
    scores, items = {}, {}
    for lst in ranked_lists:
        for rank, it in enumerate(lst, start=1):
            scores[it["id"]] = scores.get(it["id"], 0.0) + 1.0 / (k + rank)
            items.setdefault(it["id"], it)
            if it.get("highlight") and not items[it["id"]].get("highlight"):
                items[it["id"]]["highlight"] = it["highlight"]
    fused = sorted(scores, key=lambda i: -scores[i])
    return [dict(items[i], score=round(scores[i], 5)) for i in fused]


class SearchService:
    def __init__(self, backend: SearchBackend):
        self.backend = backend
        self.embedder = get_embedder()

    def search(self, q: SearchQuery) -> dict:
        t0 = time.perf_counter()
        mode = q.mode if q.q else "fulltext"  # sem texto -> apenas filtros
        window = q.offset + q.page_size
        if mode == "fulltext":
            total, items = self.backend.fulltext(q, q.page_size, q.offset)
        else:
            vec = self.embedder.embed([q.q])[0]
            k = max(50, window)
            sem = self.backend.semantic(q, vec, k)
            if mode == "semantic":
                total, items = len(sem), sem[q.offset:window]
            else:  # hybrid
                ft_total, ft = self.backend.fulltext(q, k, 0)
                fused = rrf(ft, sem)
                total, items = len(fused), fused[q.offset:window]
        return {
            "query": q.q, "mode": mode, "backend": self.backend.name,
            "page": q.page, "page_size": q.page_size, "total": total,
            "took_ms": round((time.perf_counter() - t0) * 1000, 2),
            "items": items,
        }

    def suggest(self, prefix: str, user_id=None, limit: int = 5) -> dict:
        t0 = time.perf_counter()
        return {"query": prefix, "suggestions": self.backend.suggest(prefix, user_id, limit),
                "took_ms": round((time.perf_counter() - t0) * 1000, 2)}


# --------------------------------------------------------------------------- pipeline de indexação
class Indexer:
    """Consumidor de eventos `document.*` vindos do monólito (Outbox -> broker -> indexer).

    Cada evento carrega o snapshot do documento + `version` (monotônica, ex.: updated_at em ms).
    Regras: (1) enriquecer com embedding; (2) upsert condicional por versão (idempotente e
    tolerante a reordenação); (3) delete = tombstone lógico (`deleted=true`) com versão, para que
    um `updated` atrasado não "ressuscite" o documento; tombstones são expurgados na reconciliação.
    """

    def __init__(self, backend: SearchBackend, batch_size: int = 50):
        self.backend, self.batch_size = backend, batch_size
        self.embedder = get_embedder()

    def handle(self, events: list) -> dict:
        totals = {"applied": 0, "stale": 0}
        for i in range(0, len(events), self.batch_size):
            batch = events[i:i + self.batch_size]
            docs = []
            for ev in batch:
                d = dict(ev["document"])
                d["version"] = ev["version"]
                d["deleted"] = ev["type"] == "document.deleted"
                docs.append(d)
            vectors = self.embedder.embed([doc_text(d) for d in docs])
            for d, v in zip(docs, vectors):
                d["embedding"] = v
            r = self.backend.upsert(docs)
            totals["applied"] += r["applied"]
            totals["stale"] += r["stale"]
        return totals


def reconcile(source_docs: list, backend: SearchBackend, indexer: Indexer, purge_tombstones=True) -> dict:
    """Anti-entropia: compara (id, version) da fonte da verdade (monólito) com o índice e corrige.

    - ausente no índice            -> reindexa (evento perdido)
    - versão do índice < da fonte   -> reindexa (evento atrasado/perdido)
    - presente no índice e não na fonte (ou tombstone) -> expurga (delete perdido/lixo)
    """
    src = {d["id"]: d for d in source_docs}
    idx = backend.versions()
    missing = [i for i in src if i not in idx]
    outdated = [i for i in src if i in idx and idx[i][0] < src[i]["version"]]
    orphans = [i for i in idx if i not in src and (purge_tombstones or not idx[i][1])]
    events = [{"type": "document.updated", "version": src[i]["version"], "document": src[i]}
              for i in missing + outdated]
    if events:
        indexer.handle(events)
    if orphans:
        backend.purge(orphans)
    backend.refresh()
    return {"missing": sorted(missing), "outdated": sorted(outdated), "orphans": sorted(orphans)}

