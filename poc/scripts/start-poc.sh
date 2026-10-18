#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="$PROJECT_ROOT/.env"
COMPOSE=(
  docker compose
  --project-name paperless_acl_poc
  --env-file "$ENV_FILE"
  -f "$PROJECT_ROOT/docker/docker-compose.yml"
  -f "$PROJECT_ROOT/poc/docker-compose.poc.yml"
)

[[ -f "$ENV_FILE" ]] || {
  echo "Erro: execute ./poc/scripts/setup-poc.sh primeiro." >&2
  exit 1
}

"${COMPOSE[@]}" up --detach --build
"${COMPOSE[@]}" ps

