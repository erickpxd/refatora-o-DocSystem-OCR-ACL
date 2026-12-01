---
title: "Erros do Search Service"
---

| HTTP | Interpretação |
| --- | --- |
| 401 / 403 | Credencial ausente ou inválida / credencial válida sem escopo |
| 404 | Projeção a excluir ausente, ou endpoint de métricas desativado |
| 413 / 414 / 422 | Limite de corpo ou lote / query string longa / validação |
| 429 | Limite de taxa. Consulte `Retry-After`. |
| 503 | Token do escopo desconfigurado ou storage indisponível na sonda |

Em bulk, um HTTP 200 pode conter itens `failed`. Verifique o resultado individual e conserve os IDs para reconciliação. Na UI, a ACL pode recorrer ao Tantivy em falha ou resposta vazia, conforme as flags.

[Contrato completo](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/blob/7cf94bb856a0f10a01515001ea1c048fd81c4138/openapi.yaml) · [Política de roteamento](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docs/search-routing.md)
