---
title: "Integração entre serviços"
---

| Origem | Destino | Integração |
| --- | --- | --- |
| Worker → ACL OCR | OCR Service | HTTP síncrono dentro da tarefa Celery, com contrato versionado |
| API Django → ACL de busca | Search Service | Consulta interna para um token ASCII alfanumérico simples, quando habilitada |
| Backfill | API Paperless e Search Service | Leitura paginada e upsert da projeção |
| BFF opcional | Paperless e Search Service | Composição de API com identidade de usuário no Paperless e token técnico de leitura no Search |

O Paperless armazena documentos e aplica permissões. Match remoto, fallback e modos legados passam pelo controle de visibilidade antes da entrega pela UI.

[Sequências](/03-architecture/Sequence-Diagrams) · [Guia do BFF](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/bff/README.md)
