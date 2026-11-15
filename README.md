# Search Service

Fundação independente da fase 2. A API autentica indexação e consulta com
Bearer token e persiste documentos em um banco SQLite pertencente ao serviço.
O contrato de repositório permite trocar o mecanismo sem acoplar casos de uso.

- `POST /api/v1/search/index`
- `DELETE /api/v1/search/index/{document_id}` (remove a projeção durante rollback)
- `GET /api/v1/search/query?q=...`
- Swagger UI: `/docs`
- OpenAPI: `/openapi.json`
- Saúde e storage: `/health`

## Execução independente

```bash
docker build -t paperless-search-service:local .
docker run --rm -p 8002:8002 \
  -e SEARCH_SERVICE_TOKEN=change-me-local \
  -v paperless-search-data:/data \
  paperless-search-service:local
```

Execute `make test` para validar autenticação, OpenAPI e persistência no Python
3.12. A integração da SPA/Gateway do Paperless com esses endpoints ainda
pertence à fase 2 e fica no repositório `capstone-paperless-ngx`.

## Laboratório 7 — idempotência e rollback

A atividade em grupo usa `document_id` como chave idempotente de upsert e o
endpoint `DELETE /api/v1/search/index/{document_id}` para reversão controlada
de projeções. A remoção retorna 204 sem corpo; uma repetição retorna 404 e não
afeta documentos, OCR ou metadados autoritativos do Paperless.
