# Search Service

Fundação independente da fase 2. A API autentica indexação e consulta com
Bearer token e persiste documentos em um banco SQLite pertencente ao serviço.
O contrato de repositório permite trocar o mecanismo sem acoplar casos de uso.

- `POST /api/v1/search/index`
- `GET /api/v1/search/query?q=...`
- Swagger UI: `/docs`
- OpenAPI: `/openapi.json`
- Saúde e storage: `/health`

O Compose monta `/data` em volume próprio. A integração da SPA/Gateway do
Paperless com esses endpoints ainda pertence à fase 2.
