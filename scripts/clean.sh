#!/usr/bin/env bash
# RESET DESTRUTIVO: remove contêineres, redes E volumes (banco, acervo,
# índice de busca e fila). Equivale a `docker compose down -v`.
# O .env e as pastas do host consume/ e export/ são preservados.
#
# Uso: ./scripts/clean.sh          (pede confirmação)
#      ./scripts/clean.sh --yes    (sem confirmação; use com cuidado)
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

require_docker
require_env

project="$(config_value COMPOSE_PROJECT_NAME paperless_capstone)"

if [[ "${1:-}" != "--yes" ]]; then
  warn "Isto apagará TODOS os dados do projeto '$project':"
  warn "  volumes ${project}_pgdata, _media, _data e _brokerdata."
  read -r -p "Digite o nome do projeto ($project) para confirmar: " answer
  [[ "$answer" == "$project" ]] || die "Confirmação não confere. Nada foi removido."
fi

compose --profile office down --volumes --remove-orphans
ok "Ambiente resetado. Recrie com: make up && make createsuperuser"
