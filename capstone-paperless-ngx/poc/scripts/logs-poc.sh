#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="$PROJECT_ROOT/.env"

docker compose \
  --project-name paperless_acl_poc \
  --env-file "$ENV_FILE" \
  -f "$PROJECT_ROOT/docker/docker-compose.yml" \
  -f "$PROJECT_ROOT/poc/docker-compose.poc.yml" \
  logs --follow --tail=100 "$@"

