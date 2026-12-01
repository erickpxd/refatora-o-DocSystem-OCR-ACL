---
title: "C4 · Nível 2 · Contêineres"
---

A visão representa a stack iniciada por `make modernized-up`, com o Compose base e o overlay modernizado. API e worker pertencem ao serviço Compose `webserver`; a SPA roda no navegador.

![Diagrama de contêineres com SPA Angular, API Django, worker Celery, OCR, Search e armazenamentos](/assets/diagrams/rendered/c4-container-reference.png)

[Fonte PlantUML](/assets/diagrams/plantuml/c4-container.puml) · [Render PlantUML](/assets/diagrams/rendered/c4-container.png) · [Arte vetorial de referência](/assets/diagrams/rendered/c4-container-reference.svg)

- **Ingestão e OCR.** A API enfileira a ingestão no Valkey. O worker chama o OCR Service pela ACL e pode recorrer ao OCR local quando o fallback está habilitado. PostgreSQL e mídia guardam o resultado.
- **Busca.** Com `SEARCH_ACL_ENABLED=true`, consultas simples podem ir ao Search. Tantivy atende o caminho padrão e as consultas que ficam no legado. O Paperless aplica permissões e paginação.
- **Índice moderno.** O backfill sob demanda lê documentos e tags pela API. Em modo de escrita, envia projeções ao índice SQLite FTS5 no volume `searchdata`.
- **Perfis opcionais.** O BFF tem overlay próprio. Flagsmith integra o protótipo do Laboratório 8. As ACLs representadas usam variáveis de ambiente.

[Componentes das ACLs](/03-architecture/C4-Component)
