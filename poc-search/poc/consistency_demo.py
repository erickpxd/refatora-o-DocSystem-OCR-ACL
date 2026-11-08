"""PoC — consistência eventual: visibilidade, eventos fora de ordem/duplicados, tombstones e
reconciliação (anti-entropia). Executa os mesmos cenários nos dois bancos.

Uso: docker compose run --rm poc python -m poc.consistency_demo   -> results/consistency.md
"""
import copy
import json
import time
from pathlib import Path

from search_service import config
from search_service.backends.base import SearchQuery
from search_service.service import Indexer, make_backend, reconcile

OUT = Path("results")


def ev(kind, version, doc):
    return {"type": f"document.{kind}", "version": version, "document": doc}


def visibility_lag_ms(backend, indexer, doc):
    """Tempo entre o ACK da escrita e o documento aparecer na busca (read-your-writes)."""
    indexer.handle([ev("created", 1, doc)])
    t0 = time.perf_counter()
    q = SearchQuery(q="quartzozyx", mode="fulltext")
    while True:
        total, _ = backend.fulltext(q, 1, 0)
        if total:
            return round((time.perf_counter() - t0) * 1000, 1)
        if time.perf_counter() - t0 > 5:
            return None
        time.sleep(0.01)


def run(name, docs):
    backend = make_backend(name)
    backend.setup(reset=True)
    idx = Indexer(backend)
    idx.handle([ev("created", d["version"], d) for d in docs])
    backend.refresh()
    out = {}

    probe = {"id": 1000, "title": "Documento de teste quartzozyx", "content": "teste de visibilidade",
             "correspondent": None, "document_type": None, "tags": [], "created": "2024-01-01",
             "owner_id": 1, "viewer_ids": []}
    out["visibility_lag_ms"] = visibility_lag_ms(backend, idx, probe)

    # 2) eventos fora de ordem + duplicados: v3 chega, depois v2 (atrasado) e v3 de novo
    base = copy.deepcopy(docs[0])
    v2, v3 = dict(base, title=base["title"] + " (v2)"), dict(base, title=base["title"] + " (v3)")
    r1 = idx.handle([ev("updated", 3, v3)])
    r2 = idx.handle([ev("updated", 2, v2), ev("updated", 3, v3)])
    backend.refresh()
    out["out_of_order"] = {"v3": r1, "v2_atrasado+v3_duplicado": r2, "titulo_final": backend.get(base["id"])["title"]}

    # 3) delete (v4) seguido de update atrasado (v3): tombstone impede "ressurreição"
    d2 = docs[1]
    idx.handle([ev("deleted", 4, d2)])
    r3 = idx.handle([ev("updated", 3, dict(d2, title="não deveria voltar"))])
    backend.refresh()
    doc = backend.get(d2["id"])
    visible = bool(doc) and not doc["deleted"]
    out["tombstone"] = {"update_atrasado": r3, "documento_visivel": visible}

    # 4) deriva + reconciliação: evento perdido (doc 5 não foi indexado), atualização perdida
    #    (doc 6 v2 na fonte), órfão (doc 1000 não existe no monólito) e tombstone do doc 2
    source = [copy.deepcopy(d) for d in docs if d["id"] != 2] + [
        {"id": 81, "title": "Comprovante de pagamento PIX", "content": "Transferência PIX de R$ 250,00.",
         "correspondent": "Banco Horizonte S.A.", "document_type": "Comprovante", "tags": ["financeiro"],
         "created": "2024-11-01", "owner_id": 1, "viewer_ids": [], "version": 1}
    ]
    for d in source:
        if d["id"] == 6:
            d.update(version=2, title=d["title"] + " (editado no monólito)")
        if d["id"] == 1:
            d.update(version=3, title=v3["title"])
    rep = reconcile(source, backend, idx)
    after = reconcile(source, backend, idx)  # segunda passada deve ser vazia (convergiu)
    out["reconcile"] = {"1a_passada": rep, "2a_passada": after,
                        "doc6_titulo": backend.get(6)["title"], "doc81_presente": backend.get(81) is not None}
    return out


def main():
    OUT.mkdir(exist_ok=True)
    docs = json.loads(Path(config.DATASET_PATH).read_text(encoding="utf-8"))
    results = {name: run(name, docs) for name in ("elasticsearch", "postgres")}
    (OUT / "consistency.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    es, pg = results["elasticsearch"], results["postgres"]
    md = ["# Cenários de consistência eventual\n",
          "| Cenário | Elasticsearch | PostgreSQL + pgvector |", "|---|---|---|",
          f"| Atraso de visibilidade após escrita (ms) | {es['visibility_lag_ms']} | {pg['visibility_lag_ms']} |",
          f"| v3 → v2 atrasado → v3 duplicado (aplicados/descartados) | {es['out_of_order']['v2_atrasado+v3_duplicado']} | {pg['out_of_order']['v2_atrasado+v3_duplicado']} |",
          f"| Título final | {es['out_of_order']['titulo_final']} | {pg['out_of_order']['titulo_final']} |",
          f"| Delete v4 + update v3 atrasado → doc visível? | {es['tombstone']['documento_visivel']} | {pg['tombstone']['documento_visivel']} |",
          f"| Reconciliação 1ª passada | {es['reconcile']['1a_passada']} | {pg['reconcile']['1a_passada']} |",
          f"| Reconciliação 2ª passada (convergência) | {es['reconcile']['2a_passada']} | {pg['reconcile']['2a_passada']} |",
          f"| Doc 81 restaurado / Doc 6 atualizado | {es['reconcile']['doc81_presente']} / {es['reconcile']['doc6_titulo']} | {pg['reconcile']['doc81_presente']} / {pg['reconcile']['doc6_titulo']} |"]
    (OUT / "consistency.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
