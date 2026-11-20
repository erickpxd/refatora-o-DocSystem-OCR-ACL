# =============================================================================
# Paperless Migration Capstone — atalhos operacionais
# Execute `make` (ou `make help`) para listar os comandos.
# Os alvos delegam para scripts/ — quem não usa make pode chamá-los direto.
# =============================================================================

SHELL         := /usr/bin/env bash
.SHELLFLAGS   := -eu -o pipefail -c
.DEFAULT_GOAL := help

COMPOSE := docker compose --env-file .env -f docker/docker-compose.yml
COMPOSE_MODERNIZED := docker compose --env-file .env -f docker/docker-compose.yml -f docker/docker-compose.modernized.yml
SERVICE ?=

.PHONY: help setup up up-office down restart status logs healthcheck \
        createsuperuser shell shell-db export config clean \
        poc-setup poc-up poc-test poc-down \
        modernized-up modernized-down modernized-logs services-test benchmark \
        search-backfill-dry-run search-backfill search-backfill-rollback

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

search-backfill-dry-run: ## Valida o backfill Paperless -> Search sem escrever
	@$(COMPOSE_MODERNIZED) --profile tools run --rm --no-deps search-backfill

search-backfill: ## Aplica o backfill e grava manifesto para rollback
	@$(COMPOSE_MODERNIZED) --profile tools run --rm --no-deps search-backfill \
		python search_backfill.py --apply --manifest /manifests/search-backfill-manifest.jsonl

search-backfill-rollback: ## Remove do Search somente os IDs do manifesto
	@$(COMPOSE_MODERNIZED) --profile tools run --rm --no-deps search-backfill \
		python search_backfill.py --rollback --manifest /manifests/search-backfill-manifest.jsonl
