#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$PROJECT_ROOT/docker/docker-compose.yml"
ENV_FILE="$PROJECT_ROOT/.env"

[[ -f "$ENV_FILE" ]] || {
  echo "Erro: .env ausente. Execute ./scripts/setup.sh primeiro." >&2
  exit 1
}

# Aceita um servico opcional, por exemplo: ./scripts/logs.sh webserver
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" logs --follow --tail=100 "$@"

