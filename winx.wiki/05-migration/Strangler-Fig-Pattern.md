---
title: "Strangler Fig"
---

A extração ocorre atrás das entradas existentes. O primeiro corte substitui o parser de OCR via entry point. O segundo corte encaminha as consultas elegíveis via ACL de busca. A API pública e os caminhos legados suportam transição e fallback.

| Corte | Chave | Caminho legado |
| --- | --- | --- |
| OCR de novos documentos | `OCR_ACL_ENABLED` | Parser OCR local |
| Consultas simples | `SEARCH_ACL_ENABLED` | Tantivy |
| Projeções de busca | Backfill por comando | Tantivy continua sendo atualizado pelo Paperless |

As duas chaves das ACLs são globais. O runbook define sombra como comparação com flag desligada e canário como janela curta de roteamento, limitada pela política de consultas elegíveis.

[Roadmap histórico do OCR](/15-laboratories/Laboratory-03/atividade-3/roadmap-migracao) · [Runbook atual](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docs/migration-runbook.md)
