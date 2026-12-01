---
title: "Paperless-ngx"
---

O Paperless-ngx é um gerenciador de documentos digitais. Aceita uploads e consumo por diretório, extrai texto, organiza documentos por metadados e permite pesquisa com controle de acesso. A modernização usa a base v3.2.1.

A SPA Angular chama a API Django REST Framework. A API entrega ingestão ao Celery via Valkey. O pipeline grava metadados e texto no PostgreSQL, arquivos no volume de mídia e atualiza o índice Tantivy.

[Diagnóstico funcional do Laboratório 3](/15-laboratories/Laboratory-03/legacy-analysis)
