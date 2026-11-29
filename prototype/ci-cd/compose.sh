#!/usr/bin/env bash
# Configuração compartilhada pelos scripts locais do Lab 9.
lab9_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$lab9_root"
export COMPOSE_PROJECT_NAME="${LAB9_PROJECT:-paperless-lab9}"
lab9_env="${LAB9_ENV_FILE:-$lab9_root/.env.lab9}"
lab9_images="${LAB9_IMAGES_FILE:-$lab9_root/reports/lab9-ci/images.env}"
lab9_compose=(
  docker compose --project-name "$COMPOSE_PROJECT_NAME"
  --env-file "$lab9_env" --env-file "$lab9_images"
  -f docker/docker-compose.yml -f docker/docker-compose.modernized.yml
  -f prototype/ci-cd/images.compose.yml -f prototype/ci-cd/docker-compose.override.yml
  -f docker/docker-compose.observability.yml -f prototype/observability/docker-compose.yml
)
