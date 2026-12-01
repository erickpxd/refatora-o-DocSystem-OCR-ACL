---
title: "Sequência planejada da migração de OCR"
---

**Estado:** proposta da Atividade 3; não implementada. O diagrama inclui
shadow, canário, idempotência e rollback futuros. O fluxo realmente validado na
PoC termina no OCR Mock e está documentado na Atividade 2.

![Sequência planejada da migração de OCR](/assets/diagrams/rendered/lab03-ocr-migration-sequence-planned.png)

[Fonte PlantUML](/assets/diagrams/plantuml/lab03-ocr-migration-sequence-planned.puml) · [Mermaid original](/assets/diagrams/mermaid/lab03-ocr-migration-sequence-planned.mmd)

No shadow, a implementação futura deve garantir que somente o resultado legado
alimente persistência e índice. No canário, o resultado externo só será
autoritativo para coortes explícitas e observáveis.

