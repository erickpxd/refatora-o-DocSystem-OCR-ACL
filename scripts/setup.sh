#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$PROJECT_ROOT/docker/docker-compose.yml"
ENV_FILE="$PROJECT_ROOT/.env"

command -v docker >/dev/null 2>&1 || {
  echo "Erro: Docker nao encontrado. Consulte docs/setup.md." >&2
  exit 1
}

docker compose version >/dev/null 2>&1 || {
  echo "Erro: plugin Docker Compose nao encontrado. Consulte docs/setup.md." >&2
  exit 1
}

mkdir -p "$PROJECT_ROOT/consume" "$PROJECT_ROOT/export" "$PROJECT_ROOT/docs/screenshots"

if [[ ! -f "$ENV_FILE" ]]; then
  cp "$PROJECT_ROOT/.env.example" "$ENV_FILE"
  db_password="$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"
  secret_key="$(od -An -N48 -tx1 /dev/urandom | tr -d ' \n')"
  ocr_service_token="$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')"
  sed -i "s/^PAPERLESS_DBPASS=.*/PAPERLESS_DBPASS=$db_password/" "$ENV_FILE"
  sed -i "s/^PAPERLESS_SECRET_KEY=.*/PAPERLESS_SECRET_KEY=$secret_key/" "$ENV_FILE"
  sed -i "s/^OCR_SERVICE_TOKEN=.*/OCR_SERVICE_TOKEN=$ocr_service_token/" "$ENV_FILE"
  echo "Arquivo .env criado com segredos aleatorios. Revise-o antes de compartilhar o ambiente."
else
  echo "Arquivo .env existente preservado."
fi

docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" config --quiet
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" pull

echo "Preparacao concluida. Inicie o ambiente com ./scripts/start.sh"

