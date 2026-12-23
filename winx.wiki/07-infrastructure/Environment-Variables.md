---
title: "Variáveis de ambiente"
---

| Área | Variáveis principais |
| --- | --- |
| Paperless | `PAPERLESS_PORT`, `PAPERLESS_URL`, `PAPERLESS_DBPASS`, `PAPERLESS_SECRET_KEY` |
| OCR integrado | `OCR_ACL_ENABLED`, `OCR_ACL_FALLBACK_ENABLED`, `OCR_ACL_ENDPOINT`, `OCR_SERVICE_TOKEN` |
| Busca integrada | `SEARCH_ACL_ENABLED`, `SEARCH_ACL_ENDPOINT`, `SEARCH_ACL_FALLBACK_ENABLED`, `SEARCH_ACL_FALLBACK_ON_EMPTY`, `SEARCH_SERVICE_TOKEN` |
| Backfill | `PAPERLESS_API_TOKEN` e credencial de escrita do Search |
| Observabilidade | `GRAFANA_ADMIN_PASSWORD`, configuração do exportador OTLP |

O exemplo do capstone declara as duas ACLs como `false`. Se a variável de OCR for omitida, o overlay modernizado usa `true`. Declare as escolhas no `.env` local e mantenha segredos fora do versionamento.

[Exemplo do capstone](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/.env.example) · [Exemplo OCR](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/-/blob/c5651bdc2bcd71127ece9d4aa612c458d694f7ec/.env.example) · [Exemplo Search](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/blob/7cf94bb856a0f10a01515001ea1c048fd81c4138/.env.example)
