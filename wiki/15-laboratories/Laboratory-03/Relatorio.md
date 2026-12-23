---
title: "Laboratório 3 — Modernização incremental do OCR"
---

> Este relatório registra o estado durante a atividade. Consulte a [arquitetura atual](/03-architecture/Architecture-Overview) para a visão consolidada.

Esta é a página principal do Laboratório 3. Ela reúne a análise do
Paperless-ngx v3.2.1, a PoC da Anti-Corruption Layer e o planejamento da
migração incremental do OCR.

[[_TOC_]]

## Atividades

1. [Atividade 1 — Mapeamento de integrações e fronteiras](/15-laboratories/Laboratory-03/atividade-1)
2. [Atividade 2 — PoC da Anti-Corruption Layer](/15-laboratories/Laboratory-03/atividade-2)
3. [Atividade 3 — Migração segura e incremental](/15-laboratories/Laboratory-03/atividade-3)

Consulte também os [links prontos para entrega](/15-laboratories/Laboratory-03/entregas).

## Ambiente e análise funcional

- [Configuração do ambiente](/15-laboratories/Laboratory-03/setup)
- [Análise funcional do legado](/15-laboratories/Laboratory-03/legacy-analysis)
- [Fluxos de upload, OCR, busca e autenticação](/15-laboratories/Laboratory-03/flows)
- [Execução da PoC](/15-laboratories/Laboratory-03/poc/README)
- [Capturas de tela](/15-laboratories/Laboratory-03/screenshots/README)

## Arquitetura e decisões

- [C4 Nível 2 da PoC](/15-laboratories/Laboratory-03/diagrams/c4-container-poc)
- [Sequência atual do OCR](/15-laboratories/Laboratory-03/diagrams/ocr-sequence-current)
- [Sequência planejada da migração](/15-laboratories/Laboratory-03/diagrams/ocr-migration-sequence-planned)
- [ADR 0001 — parser externo como ACL](/15-laboratories/Laboratory-03/adr/0001-parser-externo-como-acl-ocr)
- [ADR 0002 — contrato HTTP e versionamento](/15-laboratories/Laboratory-03/adr/0002-contrato-http-e-versionamento)
- [ADR 0003 — fallback, retry e idempotência](/15-laboratories/Laboratory-03/adr/0003-fallback-retry-e-idempotencia)
- [ADR 0004 — autenticação entre serviços](/15-laboratories/Laboratory-03/adr/0004-autenticacao-entre-servicos)
- [ADR 0005 — evolução para OCR real](/15-laboratories/Laboratory-03/adr/0005-evolucao-para-ocr-real)

## Evidências

- [Execução integrada da PoC](/15-laboratories/Laboratory-03/evidence/integration-run-2026-10-18)
- [Auditoria do contrato](/15-laboratories/Laboratory-03/evidence/contract-audit-2026-10-18)
- [Catálogo de capturas](/15-laboratories/Laboratory-03/screenshots/README)

## Estado

- [x] Diagnóstico do código oficial concluído.
- [x] PoC local com OCR Mock concluída e validada.
- [x] Planejamento da migração concluído.
- [ ] OCR real, shadow mode e canário — fases futuras, não implementadas.
