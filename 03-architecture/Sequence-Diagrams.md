---
title: "Sequências de integração"
---

## Upload, OCR e persistência

O upload aceita a tarefa antes de o worker concluir. O caminho remoto passa por validação de contrato e integridade. Com o fallback ativo, uma falha elegível pode ser atendida pelo parser local.

![Sequência de upload e OCR](/assets/diagrams/rendered/sequence-upload-ocr.png)

[Fonte PlantUML](/assets/diagrams/plantuml/sequence-upload-ocr.puml)

## Busca com roteamento e fallback

A política decide se a busca vai ao Search. Os IDs retornados passam pelo queryset autorizado do Paperless antes da resposta.

![Sequência de busca com fallback](/assets/diagrams/rendered/sequence-search.png)

[Fonte PlantUML](/assets/diagrams/plantuml/sequence-search.puml) · [Política de roteamento](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docs/search-routing.md)
