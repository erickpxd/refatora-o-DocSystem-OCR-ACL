# Laboratório 3 — Modernização incremental do OCR

Este diretório reúne exclusivamente os artefatos do Laboratório 3 sobre o
Paperless-ngx v3.2.1 e a PoC de Anti-Corruption Layer para OCR.

## Visão geral

- [Configuração do ambiente](setup.md)
- [Análise funcional do legado](legacy-analysis.md)
- [Fluxos de upload, OCR, busca e autenticação](flows.md)
- [Execução da PoC](poc/README.md)
- [Capturas de tela](screenshots/README.md)

## Atividades

1. [Atividade 1 — diagnóstico e inventário de integrações](atividade-1/inventario-integracoes.md)
2. [Atividade 2 — ACL, OCR Mock e resultados da PoC](atividade-2/arquitetura-acl.md)
3. [Atividade 3 — planejamento da migração](atividade-3/README.md)

## Arquitetura e decisões

- [C4 Nível 2 da PoC](diagrams/c4-container-poc.md)
- [Sequência atual do OCR](diagrams/ocr-sequence-current.md)
- [Sequência planejada da migração](diagrams/ocr-migration-sequence-planned.md)
- [ADR 0001 — parser externo como ACL](adr/0001-parser-externo-como-acl-ocr.md)
- [ADR 0002 — contrato HTTP e versionamento](adr/0002-contrato-http-e-versionamento.md)
- [ADR 0003 — fallback, retry e idempotência](adr/0003-fallback-retry-e-idempotencia.md)
- [ADR 0004 — autenticação entre serviços](adr/0004-autenticacao-entre-servicos.md)
- [ADR 0005 — evolução para OCR real](adr/0005-evolucao-para-ocr-real.md)

## Evidências

- [Execução integrada da PoC](evidence/integration-run-2026-10-18.md)
- [Auditoria do contrato](evidence/contract-audit-2026-10-18.md)

## Estado

- diagnóstico do código oficial: concluído;
- PoC local com OCR Mock: concluída e validada;
- planejamento da migração: concluído;
- OCR real, shadow mode e canário: não implementados.

