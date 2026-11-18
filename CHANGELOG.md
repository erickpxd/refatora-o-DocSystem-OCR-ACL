# Changelog

## não lançado

- adiciona a pipeline de CI do repositório monólito (Issue 12): lint e
  formatação com Ruff fixado (`.gitlab-ci.yml`, `ruff.toml`,
  `requirements-ci.txt`), suíte da PoC com OCR mockado e
  `docker compose config` da base, da modernizada e da PoC com
  `.env.example` como env dummy; badge, comandos de reprodução local e
  convenção de merge documentados no README;
- declara a rede `backend` no overlay da PoC: `ocr-mock` era anexado a uma
  rede que só existia no overlay modernizado, então `docker compose config`
  da base + PoC falhava — defeito que a nova CI teria acusado de qualquer
  forma;
- normaliza o Python do repositório com `ruff format` e `ruff check --fix`
  (26 arquivos), sem alteração de comportamento: os 95 testes passam antes
  e depois;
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
