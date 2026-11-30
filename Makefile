# ======================================================================# Paperless Migration Capstone — atalhos operacionais
# Execute `make` (ou `make help`) para listar os comandos.
# Os alvos delegam para scripts/ — quem não usa make pode chamá-los direto.
# ======================================================================
SHELL         := /usr/bin/env bash
.SHELLFLAGS   := -eu -o pipefail -c
.DEFAULT_GOAL := help

COMPOSE := docker compose --env-file .env -f docker/docker-compose.yml
COMPOSE_MODERNIZED := docker compose --env-file .env -f docker/docker-compose.yml -f docker/docker-compose.modernized.yml
COMPOSE_OBSERVABILITY := $(COMPOSE_MODERNIZED) -f docker/docker-compose.observability.yml
COMPOSE_BFF := $(COMPOSE_MODERNIZED) -f docker/docker-compose.bff.yml
SERVICE ?=
# Janela dos contadores de ACL (formato do `docker compose logs --since`).
SINCE ?= 1h

.PHONY: help setup up up-office down restart status logs healthcheck \
        createsuperuser shell shell-db export config clean \
        poc-setup poc-up poc-test poc-down \
        modernized-up modernized-down modernized-logs services-test benchmark \
        observability-up observability-down observability-smoke acl-stats acl-check trace \
        search-backfill-dry-run search-backfill search-backfill-rollback backup \
        bff-up bff-down browser-e2e toggles-test contract-test e2e-test prototype-test upload-search-e2e test e2e

help: ## Lista os comandos disponíveis
	@printf "\nUso: make <alvo> [SERVICE=<serviço>]\n\n"
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'
	@printf "\nFluxo inicial: make setup && make up && make createsuperuser\n\n"

## --- Ciclo de vida (Legado) -------------------------------------------------
setup: ## Valida pré-requisitos, cria .env com segredos e baixa imagens
	@./scripts/setup.sh

up: ## Sobe a stack legada e aguarda ficar saudável
	@./scripts/start.sh

up-office: ## Sobe a stack com Tika + Gotenberg (Office/e-mail)
	@./scripts/start.sh --office

down: ## Para os serviços preservando os dados
	@./scripts/stop.sh

restart: ## Reinicia todos os serviços ou apenas SERVICE
	@$(COMPOSE) restart $(SERVICE)

clean: ## [DESTRUTIVO] Remove contêineres e volumes (down -v), pede confirmação
	@./scripts/clean.sh

## --- Observabilidade --------------------------------------------------------
status: ## Mostra contêineres, estado e saúde
	@$(COMPOSE) --profile office ps

logs: ## Acompanha logs de todos os serviços ou apenas SERVICE
	@./scripts/logs.sh $(SERVICE)

healthcheck: ## Verificação ponta a ponta (HTTP, Celery, banco, broker, OCR e Search Service)
	@./scripts/healthcheck.sh

config: ## Valida a sintaxe e a interpolação do docker-compose.yml
	@$(COMPOSE) config --quiet && echo "docker-compose.yml válido."

## --- Administração ----------------------------------------------------------
createsuperuser: ## Cria o administrador da UI web (interativo)
	@./scripts/createsuperuser.sh

shell: ## Abre bash no webserver como usuário paperless
	@$(COMPOSE) exec --user paperless webserver bash

shell-db: ## Abre psql no banco do Paperless
	@$(COMPOSE) exec db sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

export: ## Exporta acervo e metadados para ./export (document_exporter)
	@$(COMPOSE) exec -T webserver document_exporter ../export

## --- PoC da ACL de OCR (Mock) -----------------------------------------------
poc-setup: ## Prepara o .env para a PoC (ativa ACL, gera token)
	@./poc/scripts/setup-poc.sh

poc-up: ## Sobe a PoC (webserver com ACL + OCR Mock)
	@./poc/scripts/start-poc.sh

poc-test: ## Executa os testes automatizados e de integração da PoC
	@./poc/scripts/test-poc.sh && ./poc/scripts/test-integration.sh

poc-down: ## Para a PoC preservando os dados
	@./poc/scripts/stop-poc.sh

## --- Stack Modernizada (OCR Real + Search Service) --------------------------
modernized-up: ## Sobe a stack modernizada (Paperless + ACL + OCR Real + Search Service)
	@$(COMPOSE_MODERNIZED) up --detach --build
	@$(COMPOSE_MODERNIZED) ps

modernized-down: ## Para a stack modernizada preservando os dados
	@$(COMPOSE_MODERNIZED) down

modernized-logs: ## Acompanha logs da stack modernizada (ou SERVICE=ocr-service)
	@$(COMPOSE_MODERNIZED) logs -f $(SERVICE)

services-test: ## Executa testes nos repositórios irmãos de OCR e Search
	@./scripts/test-services.sh

benchmark: ## Executa o benchmark com 3 amostras (PNG, PDF nativo, PDF escaneado)
	@./scripts/benchmark-baseline.sh

## --- Observabilidade da integração (logs, métricas, traces) -----------------
observability-up: ## Sobe a stack modernizada + Loki, Grafana, Prometheus e Jaeger (127.0.0.1)
	@$(COMPOSE_OBSERVABILITY) up --detach --build
	@printf '\nGrafana    http://127.0.0.1:%s  (admin / GRAFANA_ADMIN_PASSWORD)\nPrometheus http://127.0.0.1:%s\nJaeger     http://127.0.0.1:%s\n\n' \
	  "$$(./scripts/lib/env-value.sh GRAFANA_PORT 3000)" \
	  "$$(./scripts/lib/env-value.sh PROMETHEUS_PORT 9090)" \
	  "$$(./scripts/lib/env-value.sh JAEGER_UI_PORT 16686)"

observability-down: ## Para a camada de observabilidade e a stack modernizada (dados preservados)
	@$(COMPOSE_OBSERVABILITY) down

observability-smoke: ## Fumaça: ACL de busca real -> Search Service real -> Jaeger (trace com raiz)
	@./poc/scripts/observability-smoke.sh

acl-stats: ## Contadores das ACLs (sucesso, fallback, latência) dos logs; SINCE=1h
	@$(COMPOSE) logs --no-color --no-log-prefix --since $(SINCE) webserver \
	  | python3 scripts/acl_stats.py

acl-check: ## Alerta manual: sai com código 1 se um limite das ACLs for ultrapassado
	@$(COMPOSE) logs --no-color --no-log-prefix --since $(SINCE) webserver \
	  | python3 scripts/acl_stats.py --check

trace: ## Segue um trace_id nos logs do monólito, OCR e Search: make trace ID=<id>
	@test -n "$(ID)" || { echo "Uso: make trace ID=<trace_id>"; exit 2; }
	@$(COMPOSE_MODERNIZED) logs --no-color --since $(SINCE) webserver search-service ocr-service \
	  | python3 scripts/acl_stats.py --trace "$(ID)"

search-backfill-dry-run: ## Valida o backfill Paperless -> Search sem escrever
	@$(COMPOSE_MODERNIZED) --profile tools run --rm --no-deps search-backfill

search-backfill: ## Aplica o backfill e grava manifesto para rollback
	@$(COMPOSE_MODERNIZED) --profile tools run --rm --no-deps search-backfill \
		python search_backfill.py --apply --manifest /manifests/search-backfill-manifest.jsonl

search-backfill-rollback: ## Remove do Search somente os IDs do manifesto
	@$(COMPOSE_MODERNIZED) --profile tools run --rm --no-deps search-backfill \
		python search_backfill.py --rollback --manifest /manifests/search-backfill-manifest.jsonl

## --- Migração: backup pré-índice (docs/migration-runbook.md) ----------------
backup: ## Backup do banco, media/data e índice do Search em backups/<UTC>/
	@./scripts/backup.sh
## --- Atividade #2: Feature Toggles, Contrato, E2E & Rollback ----------------
toggles-test: ## Inspeciona estado dos Feature Toggles (Frontend SPA + Backend Gateway)
	@python3 -m prototype.toggles.inspect_state

contract-test: ## Executa a suíte de testes de contrato (OpenAPI 3.1 + Schemas HTTP)
	@python3 prototype/tests/contract/test_contracts.py

e2e-test: ## Executa a suíte de testes E2E nos fluxos críticos (OCR, Busca, Visualização e Rollback)
	@python3 prototype/tests/e2e/test_critical_flows_e2e.py

prototype-test: ## Executa todos os testes (Contrato + E2E) e gera relatórios JSON/JUnit e métricas
	@python3 prototype/run_all_tests.py


bff-up: ## Sobe a stack modernizada e o BFF com a configuração de identidade local
	@$(COMPOSE_BFF) up --detach --build

bff-down: ## Para a stack BFF preservando documentos, índices e recibos
	@$(COMPOSE_BFF) down


browser-e2e: ## Executa o fluxo de upload, OCR e busca no navegador em Docker isolado
	@./scripts/test-browser-e2e.sh

upload-search-e2e: ## E2E upload -> OCR -> persistência -> busca (legado e modernizado), relatório em reports/
	@./scripts/test-e2e-upload-search.sh


## --- Atalhos genéricos de teste ------------------------------------------------
test: ## Executa toda a suíte de testes (contrato + E2E + BFF)
	@$(MAKE) prototype-test
	@python3 -m pytest bff/tests -q

e2e: ## Executa os testes E2E dos fluxos críticos
	@$(MAKE) e2e-test
