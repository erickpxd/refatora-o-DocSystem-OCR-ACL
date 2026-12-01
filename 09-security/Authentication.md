---
title: "Autenticação"
---

| Fronteira | Identidade |
| --- | --- |
| Navegador → Paperless | Sessão do Paperless |
| Ferramenta de backfill → Paperless | Token de API do usuário técnico |
| ACL → OCR | Bearer `OCR_SERVICE_TOKEN` |
| ACL/backfill → Search | Bearer técnico. O serviço aceita escopos de leitura e escrita ou o token compartilhado de compatibilidade. |
| Cliente → BFF opcional | Access token RS256, com emissor, audiência e escopos configurados |

Use os procedimentos de rotação do serviço para introduzir o segredo novo antes de remover o antigo.

[Rotação OCR](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/-/blob/c5651bdc2bcd71127ece9d4aa612c458d694f7ec/docs/token-rotation.md) · [Rotação Search](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/blob/7cf94bb856a0f10a01515001ea1c048fd81c4138/docs/token-rotation.md) · [Identidade do BFF](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/bff/README.md)
