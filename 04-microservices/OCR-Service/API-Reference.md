---
title: "API do OCR Service"
---

| Método e rota | Finalidade |
| --- | --- |
| `POST /api/v1/ocr/process` | Processar documento com Bearer e contrato `1.0` |
| `POST /v1/ocr` | Rota compatível com a PoC |
| `GET /api/v1/ocr/health` e `GET /health` | Sondas do serviço |
| `GET /docs` e `GET /openapi.json` | Contrato interativo e especificação gerada |

Envie multipart com `file` binário e `options` em JSON serializado. Use `X-Contract-Version: 1.0` e `X-Request-ID` para correlação. O resultado inclui texto e metadados do contrato, com arquivo pesquisável quando solicitado.

[OpenAPI](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/-/blob/c5651bdc2bcd71127ece9d4aa612c458d694f7ec/openapi.yaml) · [Erros](./Error-Handling)
