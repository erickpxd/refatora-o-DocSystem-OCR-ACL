---
title: "Arquitetura AS-IS"
---

A linha de base do Capstone é o Paperless-ngx v3.2.1 antes da extração. A SPA usa a API Django, que enfileira a ingestão no Valkey. O worker Celery executa OCR local e grava o resultado no Paperless. As consultas usam Tantivy e passam pelo controle de acesso da aplicação.

![Contêineres do Paperless antes da extração](/assets/diagrams/rendered/as-is-container.png)

[Fonte PlantUML](/assets/diagrams/plantuml/as-is-container.puml) · [Diagnóstico legado](/02-legacy-system/Legacy-Architecture)
