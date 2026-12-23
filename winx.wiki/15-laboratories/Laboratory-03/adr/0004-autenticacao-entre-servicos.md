---
title: "ADR 0004 — Autenticação entre serviços"
---

- **Estado:** proposto para ambientes além da PoC
- **Data:** 18 de outubro de 2026

## Contexto

A PoC usa Bearer token estático em `.env` e HTTP na rede local do Compose. Isso
prova autenticação e rejeição de credenciais inválidas, mas não oferece
confidencialidade de transporte, rotação ou identidade forte de workload.

## Decisão

Manter o token compartilhado somente na PoC local. Para ambientes integrados,
exigir TLS e adotar mTLS ou token de curta duração emitido para a identidade do
worker, armazenado em secret manager e sujeito a rotação. Restringir rede,
escopo e logs; nunca registrar token, arquivo ou texto OCR completo.

## Justificativa

Documentos podem conter dados sensíveis. A autenticação precisa proteger tanto
a identidade do chamador quanto o conteúdo em trânsito.

## Alternativas

- token estático de longa duração: rejeitado para produção pelo impacto de
  vazamento e rotação manual;
- confiar apenas na rede interna: rejeitado porque localização não é identidade;
- credencial de usuário final: rejeitada por acoplar OCR à sessão do monolito.

## Consequências

- infraestrutura de certificados/tokens e rotação torna-se dependência da Fase
  2;
- readiness deve detectar credencial inválida sem expor o segredo;
- o contrato de negócio permanece independente do mecanismo de identidade.

