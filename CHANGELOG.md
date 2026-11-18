# Changelog

## não lançado

- implementa o roteamento de buscas do monólito para o Search Service
  (Issue 9): flag `SEARCH_ACL_ENABLED`, política de consultas simples,
  retries com fallback para o índice Tantivy e matriz de equivalência da
  Issue 4 (`docs/search-routing.md`).

## v0.3.0-rc.1 — 2026-11-08

- integra o OCR Service real ao Paperless por meio da ACL;
- extrai OCR e Search para repositórios Git independentes;
- ajusta o Docker Compose para construir os repositórios irmãos;
- adiciona autenticação, persistência, OpenAPI e testes dos serviços;
- move os diagramas e a auditoria arquitetural para a Wiki.

## v0.2.0-sprint-parcial

- implementa a primeira entrega funcional da modernização do OCR;
- mantém o parser legado disponível para rollback.
