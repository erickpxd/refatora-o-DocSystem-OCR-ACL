---
title: "Sequência atual do processamento OCR"
---

Visão técnica dos componentes e chamadas internas. Para o modelo funcional
resumido usado nos testes, consulte [`ocr-flow.md`](ocr-flow).

Diagrama baseado no código do Paperless-ngx `v3.2.1`, commit
`7575d6078227ebdb4cf443f263d53ebc7575aa37`.

![Sequência atual do processamento OCR](/assets/diagrams/rendered/lab03-ocr-sequence-current.png)

[Fonte PlantUML](/assets/diagrams/plantuml/lab03-ocr-sequence-current.puml) · [Mermaid original](/assets/diagrams/mermaid/lab03-ocr-sequence-current.mmd)

## Variações de entrada

- A pasta observada por `document_consumer` substitui as três primeiras etapas
  do upload HTTP e publica a mesma tarefa Celery.
- A ingestão por e-mail cria um arquivo temporário e uma signature da mesma
  tarefa `consume_file`.
- O reprocessamento chama o registry novamente e pode solicitar OCR remoto.

## Limite recomendado para a ACL

![Laboratório 3 · Proposta de fronteira da ACL](/assets/diagrams/rendered/lab03-ocr-acl-boundary.png)

[Fonte PlantUML](/assets/diagrams/plantuml/lab03-ocr-acl-boundary.puml) · [Mermaid original](/assets/diagrams/mermaid/lab03-ocr-acl-boundary.mmd)

O segundo diagrama é uma proposta, não uma implementação existente.

