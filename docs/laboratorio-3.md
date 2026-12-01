# Laboratório 3 — Modernização incremental do OCR

> Este relatório registra o estado durante a atividade. Consulte a [arquitetura atual](/03-architecture/Architecture-Overview) para a visão consolidada.

Esta é a página principal do Laboratório 3. Ela reúne a análise do
Paperless-ngx v3.2.1, a PoC da Anti-Corruption Layer e o planejamento da
migração incremental do OCR.

[[_TOC_]]

## Atividades

1. [Atividade 1 — Mapeamento de integrações e fronteiras](/docs/laboratorio-3/atividade-1)
2. [Atividade 2 — PoC da Anti-Corruption Layer](/docs/laboratorio-3/atividade-2)
3. [Atividade 3 — Migração segura e incremental](/docs/laboratorio-3/atividade-3)

Consulte também os [links prontos para entrega](/docs/laboratorio-3/entregas).

## Ambiente e análise funcional

- [Configuração do ambiente](/docs/laboratorio-3/setup)
- [Análise funcional do legado](/docs/laboratorio-3/legacy-analysis)
- [Fluxos de upload, OCR, busca e autenticação](/docs/laboratorio-3/flows)
- [Execução da PoC](/docs/laboratorio-3/poc/README)
- [Capturas de tela](/docs/laboratorio-3/screenshots/README)

## Arquitetura e decisões

- [C4 Nível 2 da PoC](/docs/laboratorio-3/diagrams/c4-container-poc)
- [Sequência atual do OCR](/docs/laboratorio-3/diagrams/ocr-sequence-current)
- [Sequência planejada da migração](/docs/laboratorio-3/diagrams/ocr-migration-sequence-planned)
- [ADR 0001 — parser externo como ACL](/docs/laboratorio-3/adr/0001-parser-externo-como-acl-ocr)
- [ADR 0002 — contrato HTTP e versionamento](/docs/laboratorio-3/adr/0002-contrato-http-e-versionamento)
- [ADR 0003 — fallback, retry e idempotência](/docs/laboratorio-3/adr/0003-fallback-retry-e-idempotencia)
- [ADR 0004 — autenticação entre serviços](/docs/laboratorio-3/adr/0004-autenticacao-entre-servicos)
- [ADR 0005 — evolução para OCR real](/docs/laboratorio-3/adr/0005-evolucao-para-ocr-real)

## Evidências

- [Execução integrada da PoC](/docs/laboratorio-3/evidence/integration-run-2026-10-18)
- [Auditoria do contrato](/docs/laboratorio-3/evidence/contract-audit-2026-10-18)
- [Catálogo de capturas](/docs/laboratorio-3/screenshots/README)

## Estado

- [x] Diagnóstico do código oficial concluído.
- [x] PoC local com OCR Mock concluída e validada.
- [x] Planejamento da migração concluído.
- [ ] OCR real, shadow mode e canário — fases futuras, não implementadas.
