---
title: "API do Search Service"
---

Todos os caminhos de negócio têm prefixo `/api/v1/search`.

| Método e sufixo | Escopo | Operação |
| --- | --- | --- |
| `GET /query` | `search:read` | Consulta por `q`, ranking e paginação do serviço |
| `POST /index` | `search:write` | Upsert de uma projeção |
| `POST /index/bulk` | `search:write` | Upsert em lote, com status individual |
| `DELETE /index/{document_id}` | `search:write` | Remoção da projeção |
| `POST /events` | `search:write` | Aplicação de evento de mudança versionado |
| `GET /reconcile` | `search:write` | Reconciliação paginada por cursor |

`/health` indica a disponibilidade do armazenamento. Consulte `/docs`, `/openapi.json` ou a especificação para os schemas completos.

[OpenAPI](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/blob/7cf94bb856a0f10a01515001ea1c048fd81c4138/openapi.yaml) · [Erros](./Error-Handling)
