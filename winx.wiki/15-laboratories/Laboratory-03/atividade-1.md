---
title: "Atividade 1 — Mapeamento de integrações e fronteiras"
---

Esta atividade identifica como o OCR se integra ao Paperless-ngx v3.2.1 e
propõe o primeiro corte arquitetural para a migração incremental com Strangler
Fig.

[[_TOC_]]

## Objetivos atendidos

- compreender o fluxo real de upload, processamento, OCR, persistência,
  indexação e busca;
- identificar limites funcionais, técnicos e de dados;
- registrar dependências, impacto e esforço de extração;
- propor o parser externo como ponto de interceptação da futura ACL;
- elaborar um plano inicial de migração incremental.

## Entregas

| Entrega | Documento |
|---|---|
| Diagnóstico e inventário de integrações | [Inventário técnico](/15-laboratories/Laboratory-03/atividade-1/inventario-integracoes) |
| Plano inicial Strangler Fig | [Seção 13 do inventário](/15-laboratories/Laboratory-03/atividade-1/inventario-integracoes#13-plano-inicial-strangler-fig) |
| Diagrama de sequência do OCR | [Sequência atual](/15-laboratories/Laboratory-03/diagrams/ocr-sequence-current) |
| Tabela de limites e dependências | [Seção 9 do inventário](/15-laboratories/Laboratory-03/atividade-1/inventario-integracoes#9-fronteiras-e-dependencias) |

## Resultado

A análise concluiu que `ParserProtocol` e `ParserRegistry` formam o limite de
menor impacto para introduzir uma ACL, preservando Celery, persistência,
indexação e o parser Tesseract legado.

## Estado

- [x] Código oficial analisado no commit informado.
- [x] Integrações e dependências documentadas.
- [x] Diagrama e plano inicial produzidos.
- [x] Nenhuma implementação realizada durante esta atividade.
