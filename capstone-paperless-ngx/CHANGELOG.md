# Changelog

## não lançado

- adiciona o teste de integração upload → OCR → persistência → busca (Issue 11),
  nos modos legado e modernizado, em stack descartável, com relatório
  JSON/JUnit e verificação de logs (`make upload-search-e2e`,
  `docs/e2e-upload-search.md`);

- adiciona o runbook de migração e rollback (Issue 10) com portões de
  validação, critérios de sombra e canário e ensaio de rollback
  (`docs/migration-runbook.md`), e `make backup` (`scripts/backup.sh`): banco,
  media/data e índice do Search com `SHA256SUMS`;

- estende a observabilidade da integração modernizada: `trace_id` em todos os
  eventos das ACLs, `X-Request-ID` e `traceparent` enviados ao OCR e ao Search
  Service (a ACL de busca não enviava nenhum identificador), contadores
  derivados dos logs (`scripts/acl_stats.py`, `make acl-stats`, `acl-check`,
  `trace`), `make healthcheck` com OCR e Search Service, camada opcional com
  Loki, Alloy, Grafana, Prometheus e Jaeger (`make observability-up`), painel
  provisionado, limites de alerta documentados e validação da camada na CI
  (`docs/observability.md`);
- fecha as lacunas dessa entrega depois de executar a stack completa: spans
  opcionais das ACLs (a ACL passa a ser a raiz da trace; `flush` no parser de
  OCR porque o filho Celery sai sem `atexit`), métricas `capstone_acl_*` e
  alertas `Acl*` derivados dos logs pelo Alloy, leitura do Docker por um proxy
  somente-leitura com o Alloy não-root, tratamento do prefixo do Celery nas
  linhas da ACL de OCR, `make observability-smoke` e testes das regras do
  GitLab que já recusaram pipelines;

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
