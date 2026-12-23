---
title: "Erros do OCR Service"
---

| Código HTTP | Classe de falha |
| --- | --- |
| 400, 413, 415, 422 | Requisição incompatível, limite, mídia ou conteúdo inválido |
| 401 | Bearer ausente ou inválido |
| 429 | Limite de taxa. A resposta informa `Retry-After`. |
| 500, 503 | Falha de motor ou indisponibilidade, incluindo configuração de token ausente |

O contrato usa `application/problem+json`. Correlacione pelo ID da requisição. A ACL limita retries e pode recorrer ao parser local conforme a configuração.

[Contrato de erros](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/-/blob/c5651bdc2bcd71127ece9d4aa612c458d694f7ec/openapi.yaml) · [Rollback de OCR](/05-migration/Rollback-Plan)
