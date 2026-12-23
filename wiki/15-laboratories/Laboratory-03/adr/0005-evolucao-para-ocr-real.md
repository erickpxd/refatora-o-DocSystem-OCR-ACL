---
title: "ADR 0005 — Evolução do Mock para OCR real"
---

- **Estado:** proposto
- **Data:** 18 de outubro de 2026

## Contexto

O Mock validou integração, mas produz texto e PDF sintéticos. O motor OCR real
terá dependências, custo, duração e falhas diferentes. Substituí-lo diretamente
sem baseline e shadow confundiria compatibilidade técnica com qualidade.

## Decisão

Implementar o OCR real atrás do contrato já consumido pela ACL, em componente
separado e sem acesso ao banco/modelos Django. Validar primeiro em corpus e
testes de contrato; depois executar shadow com legado autoritativo e somente
então canário por coortes. Se os requisitos de arquivos grandes ou jobs
assíncronos não couberem em `1.0`, criar contrato versionado em vez de quebrar a
PoC.

## Justificativa

A sequência conserva o caminho legado e torna qualidade, capacidade e
reversibilidade critérios de promoção.

## Alternativas

- trocar Mock por OCR real e ativar globalmente: rejeitada por alto risco;
- permitir acesso do serviço ao PostgreSQL/mídia do monolito: rejeitada por
  acoplamento e responsabilidade indevida;
- modificar o núcleo do `ConsumerPlugin`: rejeitada enquanto o seam de parser
  atender ao caso.

## Consequências

- Fases 2 a 4 exigem corpus, métricas, idempotência e observabilidade;
- o legado permanece operacional durante a janela de migração;
- a desativação só poderá ser avaliada após estabilidade e recuperação testada.

