---
title: "Configuração do Search Service"
---

| Variável | Uso |
| --- | --- |
| `SEARCH_SERVICE_READ_TOKEN` | Credencial de consulta |
| `SEARCH_SERVICE_WRITE_TOKEN` | Credencial de atualização e reconciliação |
| `SEARCH_SERVICE_TOKEN` | Token compartilhado de compatibilidade, com os dois escopos |
| `SEARCH_SERVICE_DB_PATH` | Caminho SQLite dentro do volume |
| `SEARCH_BULK_MAX_ITEMS` / `SEARCH_BULK_MAX_BYTES` | Limites de lote |

Na execução isolada, copie `.env.example`, configure os segredos e use `docker compose up -d --build`. O endpoint interno é `search-service:8002`.

[Exemplo de ambiente](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/blob/7cf94bb856a0f10a01515001ea1c048fd81c4138/.env.example) · [Rotação de token](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/blob/7cf94bb856a0f10a01515001ea1c048fd81c4138/docs/token-rotation.md)
