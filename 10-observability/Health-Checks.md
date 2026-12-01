---
title: "Verificações de saúde"
---

| Componente | Sonda |
| --- | --- |
| Paperless | UI/API, banco, broker e worker pelo `make healthcheck` |
| OCR | `GET /api/v1/ocr/health` |
| Search | `GET /health` e consulta autenticada pelo healthcheck do capstone |
| BFF opcional | `/healthz` para liveness e `/readyz` para readiness |

Com `HEALTHCHECK_REQUIRE_MODERNIZED=1 make healthcheck`, OCR e Search são exigidos. Aguarde a conclusão das migrações da aplicação antes de interpretar falhas durante a subida.

[Script de healthcheck](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/scripts/healthcheck.sh) · [Diagnóstico](/11-operations/Troubleshooting)
