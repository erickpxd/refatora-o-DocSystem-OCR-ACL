# PoC — Search Service (Paperless-ngx) · Database-per-Service com busca semântica

Prova de conceito do **Capstone SD6** para o microsserviço de **Busca** extraído do monólito
Paperless-ngx. Compara **Elasticsearch 8** e **PostgreSQL 16 + pgvector** como banco dedicado
do serviço (database-per-service), com busca **textual (BM25/FTS)**, **semântica (kNN sobre
embeddings)** e **híbrida (RRF)**, além de um pipeline de indexação **eventualmente consistente**.

```
monólito Paperless (Postgres = fonte da verdade)
   └─ outbox ──► broker (RabbitMQ) ──► Indexer (embedding + upsert por versão) ──► Banco de busca
                                                                                       ▲
             UI / Gateway ──► Search API (/search, /suggest) ─────────────────────────┘
             Reconciliador (job periódico) compara (id, version) monólito × índice
```

## Estrutura

| Caminho | Conteúdo |
|---|---|
| `openapi/search-api.yaml` | Contrato API-first (`/search`, `/suggest`) |
| `search_service/` | Serviço: API FastAPI, camada de aplicação (RRF, Indexer, reconciliação) e adapters |
| `search_service/backends/elastic.py` | Mapeamento + consultas Elasticsearch |
| `search_service/backends/postgres.py` | DDL (tsvector, pg_trgm, HNSW) + consultas PostgreSQL |
| `data/` | Gerador e dataset sintético (80 documentos estilo Paperless) |
| `poc/benchmark.py` | Indexa nos 2 bancos e compara consultas → `results/benchmark.md` |
| `poc/consistency_demo.py` | Cenários de consistência eventual → `results/consistency.md` |
| `docs/RELATORIO.md` / `.pdf` | Relatório de entrega |

## Como executar

```bash
docker compose --profile tools build
docker compose up -d elasticsearch postgres
docker compose run --rm poc python -m poc.benchmark          # comparação dos bancos
docker compose run --rm poc python -m poc.consistency_demo   # consistência eventual
docker compose up -d search-api                              # API em http://localhost:8085/docs

# exemplos
curl "http://localhost:8085/api/v1/search?q=conta%20de%20luz&mode=hybrid&page_size=5" -H "X-User-Id: 1"
curl "http://localhost:8085/api/v1/search?document_type=Contrato&tags=jur%C3%ADdico&page=1&page_size=10"
curl "http://localhost:8085/api/v1/suggest?q=cont&limit=5"
SEARCH_BACKEND=postgres docker compose up -d --force-recreate search-api   # troca o backend
```

> Para indexar via API: `POST /internal/v1/reconcile` (reconcilia com `data/documents.json`).
> Sem internet para baixar o modelo? Use `EMBEDDING_PROVIDER=hash` (embedder determinístico, não semântico).

