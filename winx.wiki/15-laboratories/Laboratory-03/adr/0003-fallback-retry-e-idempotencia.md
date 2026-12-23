---
title: "ADR 0003 — Fallback, retry e idempotência"
---

- **Estado:** política aceita; idempotência persistida ainda planejada
- **Data:** 18 de outubro de 2026

## Contexto

Após timeout ou quebra de conexão, a ACL não sabe se o serviço concluiu o OCR.
Repetir ou executar imediatamente o legado pode duplicar custo, produzir dois
resultados concorrentes e dificultar a escolha do resultado autoritativo.

## Decisão

Manter a PoC sem retry/fallback automático após falha ambígua. Fallback
automático só poderá ocorrer antes do envio ou quando o serviço declarar de
forma verificável que nenhum processamento aconteceu. Antes de habilitar
retries, implementar chave idempotente estável, armazenamento de resultado,
retenção, consulta e testes concorrentes. Erros determinísticos não são
retryable sem mudança da entrada/configuração.

## Justificativa

A política privilegia consistência e rastreabilidade. Falha visível é mais
segura do que persistir silenciosamente um resultado de origem incerta.

## Alternativas

- fallback em qualquer erro: rejeitado por ambiguidade e duplicação;
- retries cegos com novo request id: rejeitados porque eliminam deduplicação;
- nunca usar fallback: rejeitado como meta operacional, pois o legado é a rede
  de segurança durante o Strangler Fig.

## Consequências

- algumas tarefas exigem reconciliação manual até a idempotência existir;
- o operador precisa distinguir contenção, retry e reprocessamento;
- o serviço real deverá suportar semântica idempotente antes do canário.

