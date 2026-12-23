---
title: "Atividade 3 — Migração segura e incremental"
---

Esta atividade formaliza o próximo passo do Strangler Fig sem implementar OCR
real nem migração de produção.

[[_TOC_]]

## Entregas

| Entrega | Documento |
|---|---|
| Interfaces e contratos | [Contratos de integração](/15-laboratories/Laboratory-03/atividade-3/interfaces-contratos) |
| Roadmap geral | [Roadmap de migração](/15-laboratories/Laboratory-03/atividade-3/roadmap-migracao) |
| Validação e reversão | [Plano de validação e rollback](/15-laboratories/Laboratory-03/atividade-3/plano-validacao-rollback) |
| Sequência planejada | [Diagrama de migração](/15-laboratories/Laboratory-03/diagrams/ocr-migration-sequence-planned) |
| OpenAPI implementada | [Especificação no repositório](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/main/poc/contract/openapi.yaml) |
| Auditoria do contrato | [Evidência da auditoria](/15-laboratories/Laboratory-03/evidence/contract-audit-2026-10-18) |

## Estado

- [x] OpenAPI revisada contra cliente ACL e OCR Mock.
- [x] Interfaces observadas, implementadas e planejadas separadas.
- [x] Fases 0 a 5, critérios de avanço e rollback definidos.
- [x] Métricas, SLOs propostos e runbooks documentados.
- [x] Decisões de contrato, fallback, autenticação e OCR real registradas.
- [ ] Baseline quantitativa do legado ainda não coletada.
- [ ] OCR real, shadow mode e canário ainda não implementados.

## Critério de interpretação

Os itens futuros são planejamento, não resultados executados. A implementação
confirmada nesta etapa continua sendo somente a PoC com OCR Mock da Atividade
2.
