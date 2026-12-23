---
title: "Arquitetura de dados"
---

| Estado | Dono | Local de persistência |
| --- | --- | --- |
| Metadados, texto OCR, usuários e permissões | Paperless | PostgreSQL |
| Originais e arquivos processados | Paperless | Volume `media` |
| Índice Tantivy | Paperless | Volume `data` |
| Projeções de título, texto e tags | Search Service | SQLite FTS5, volume `searchdata` |
| Tarefas de ingestão | Celery/Valkey | Broker e volume do Valkey |
| Recibos de uploads do BFF opcional | BFF | Volume SQLite próprio |

O backfill usa `document_id` como chave de projeção. Compare IDs e conteúdo por amostra antes de habilitar consultas no índice moderno.

[Migração de dados](/05-migration/Data-Migration) · [Backup](/11-operations/Backup-and-Recovery)
