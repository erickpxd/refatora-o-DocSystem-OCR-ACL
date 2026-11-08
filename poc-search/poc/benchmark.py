"""PoC — indexa o dataset nos DOIS bancos e compara consultas (texto completo, filtros,
erros de digitação, permissão, semântica, híbrida e autocompletar).

Uso (dentro do compose):  docker compose run --rm poc python -m poc.benchmark
Saída: results/benchmark.md e results/benchmark.json
"""
import json
import statistics
import time
from pathlib import Path

from search_service import config
from search_service.backends.base import SearchQuery
from search_service.embeddings import doc_text, get_embedder
from search_service.service import Indexer, SearchService, make_backend

RUNS = 30
OUT = Path("results")


class CachedEmbedder:
    """Cacheia o embedding das consultas: a latência medida passa a ser só a do banco."""

    def __init__(self, inner):
        self.inner, self.name, self.cache = inner, inner.name, {}

    def embed(self, texts):
        out = []
        for t in texts:
            if t not in self.cache:
                self.cache[t] = self.inner.embed([t])[0]
            out.append(self.cache[t])
        return out


def tag(t):
    return lambda d: t in d["tags"]


QUERIES = [
    ("Q1 texto completo", SearchQuery(q="energia elétrica", mode="fulltext"), tag("energia")),
    ("Q2 texto + filtros (tag, data)", SearchQuery(q="fatura", mode="fulltext", tags=["financeiro"],
                                                   created_from="2024-01-01", created_to="2024-12-31"),
     lambda d: d["document_type"] == "Fatura" and d["created"].startswith("2024")),
    ("Q3 sem acento", SearchQuery(q="locacao residencial", mode="fulltext"), tag("aluguel")),
    ("Q4 erro de digitação", SearchQuery(q="imposto de rennda", mode="fulltext"), tag("impostos")),
    ("Q5 só filtro (tipo=Contrato)", SearchQuery(q="", document_type="Contrato", page_size=20),
     lambda d: d["document_type"] == "Contrato"),
    ("Q6 permissão (user 2)", SearchQuery(q="holerite salário", mode="fulltext", user_id=2),
     lambda d: d["document_type"] == "Holerite" and (d["owner_id"] == 2 or 2 in d["viewer_ids"])),
    ("Q7 semântica 'conta de luz'", SearchQuery(q="conta de luz", mode="semantic"), tag("energia")),
    ("Q8 semântica 'remédio para infecção'", SearchQuery(q="remédio para infecção", mode="semantic"),
     lambda d: d["document_type"] in ("Receita", "Laudo Médico")),
    ("Q9 híbrida 'licenciamento Honda Civic'", SearchQuery(q="licenciamento Honda Civic", mode="hybrid"), tag("veículo")),
    ("Q10 paginação (pág. 2)", SearchQuery(q="", page=2, page_size=10), lambda d: True),
]
SUGGESTS = ["cont", "nota fi", "certifcado"]


def precision_at_5(items, docs_by_id, relevant, total_relevant):
    top = items[:5]
    if not top:
        return 0.0
    hits = sum(1 for it in top if relevant(docs_by_id[it["id"]]))
    return round(hits / min(5, max(total_relevant, 1)), 2)


def timed(fn, runs=RUNS):
    for _ in range(3):
        fn()  # aquecimento
    lat = []
    for _ in range(runs):
        t0 = time.perf_counter()
        res = fn()
        lat.append((time.perf_counter() - t0) * 1000)
    lat.sort()
    return res, round(statistics.median(lat), 2), round(lat[int(0.95 * (len(lat) - 1))], 2)


def main():
    OUT.mkdir(exist_ok=True)
    docs = json.loads(Path(config.DATASET_PATH).read_text(encoding="utf-8"))
    by_id = {d["id"]: d for d in docs}
    embedder = get_embedder()
    t0 = time.perf_counter()
    embedder.embed([doc_text(d) for d in docs[:5]])
    print(f"Embedder: {embedder.name} ({(time.perf_counter() - t0) * 1000:.0f} ms p/ 5 docs)")

    report = {"embedder": embedder.name, "dataset_size": len(docs), "backends": {}}
    for name in ("elasticsearch", "postgres"):
        backend = make_backend(name)
        backend.setup(reset=True)
        events = [{"type": "document.created", "version": d["version"], "document": d} for d in docs]
        t0 = time.perf_counter()
        r = Indexer(backend).handle(events)
        backend.refresh()
        ingest_ms = round((time.perf_counter() - t0) * 1000, 1)
        svc = SearchService(backend)
        svc.embedder = CachedEmbedder(embedder)
        b = {"ingest_ms": ingest_ms, "indexed": r["applied"], "queries": [], "suggest": []}
        print(f"\n=== {name}: {r['applied']} docs indexados em {ingest_ms} ms (inclui embeddings)")
        for label, q, rel in QUERIES:
            res, p50, p95 = timed(lambda: svc.search(q))
            total_rel = sum(1 for d in docs if rel(d))
            p5 = precision_at_5(res["items"], by_id, rel, total_rel)
            top = [f"{it['title']}" for it in res["items"][:3]]
            b["queries"].append({"label": label, "total": res["total"], "relevant_in_dataset": total_rel,
                                 "p_at_5": p5, "p50_ms": p50, "p95_ms": p95, "top3": top})
            print(f"{label:<40} total={res['total']:<3} P@5={p5:<4} p50={p50}ms  top={top[:2]}")
        for s in SUGGESTS:
            res, p50, p95 = timed(lambda: svc.suggest(s, None, 5))
            sug = [x["text"] for x in res["suggestions"]]
            b["suggest"].append({"prefix": s, "p50_ms": p50, "suggestions": sug})
            print(f"suggest '{s}': {sug[:3]} ({p50}ms)")
        report["backends"][name] = b

    (OUT / "benchmark.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(report)
    print("\nResultados em results/benchmark.md")


def write_markdown(rep):
    es, pg = rep["backends"]["elasticsearch"], rep["backends"]["postgres"]
    lines = [f"# Resultados da PoC\n",
             f"Dataset: {rep['dataset_size']} documentos — embedder: `{rep['embedder']}` — {RUNS} execuções por consulta.\n",
             "| Métrica | Elasticsearch | PostgreSQL + pgvector |", "|---|---|---|",
             f"| Indexação (80 docs, inclui embeddings) | {es['ingest_ms']} ms | {pg['ingest_ms']} ms |\n",
             "## Consultas\n",
             "| Consulta | Relevantes no dataset | ES total | ES P@5 | ES p50 (ms) | PG total | PG P@5 | PG p50 (ms) |",
             "|---|---|---|---|---|---|---|---|"]
    for a, b in zip(es["queries"], pg["queries"]):
        lines.append(f"| {a['label']} | {a['relevant_in_dataset']} | {a['total']} | {a['p_at_5']} | {a['p50_ms']} "
                     f"| {b['total']} | {b['p_at_5']} | {b['p50_ms']} |")
    lines += ["\n## Top-3 por consulta\n", "| Consulta | Elasticsearch | PostgreSQL |", "|---|---|---|"]
    for a, b in zip(es["queries"], pg["queries"]):
        lines.append(f"| {a['label']} | {'<br>'.join(a['top3']) or '—'} | {'<br>'.join(b['top3']) or '—'} |")
    lines += ["\n## Autocompletar (/suggest)\n", "| Prefixo | Elasticsearch | PostgreSQL |", "|---|---|---|"]
    for a, b in zip(es["suggest"], pg["suggest"]):
        lines.append(f"| `{a['prefix']}` | {'<br>'.join(a['suggestions'][:3]) or '—'} ({a['p50_ms']} ms) "
                     f"| {'<br>'.join(b['suggestions'][:3]) or '—'} ({b['p50_ms']} ms) |")
    (OUT / "benchmark.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

