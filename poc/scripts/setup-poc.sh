#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="$PROJECT_ROOT/.env"

if [[ ! -f "$ENV_FILE" ]]; then
  "$PROJECT_ROOT/scripts/setup.sh"
fi

set_env_value() {
  local key="$1"
  local value="$2"
  if grep -q "^${key}=" "$ENV_FILE"; then
    sed -i "s|^${key}=.*|${key}=${value}|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
  fi
}

token="$(sed -n 's/^OCR_SERVICE_TOKEN=//p' "$ENV_FILE" | tail -1)"
if [[ -z "$token" || "$token" == change-me-* ]]; then
  token="$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')"
fi

set_env_value OCR_ACL_ENABLED true
set_env_value OCR_ACL_ENDPOINT http://ocr-mock:8001/v1/ocr
set_env_value OCR_SERVICE_TOKEN "$token"
set_env_value OCR_ACL_TIMEOUT_SECONDS 10
set_env_value OCR_ACL_CONNECT_TIMEOUT_SECONDS 2
set_env_value OCR_ACL_MAX_RESPONSE_BYTES 8388608
set_env_value OCR_MOCK_MAX_UPLOAD_BYTES 10485760

docker compose \
  --project-name paperless_acl_poc \
  --env-file "$ENV_FILE" \
  -f "$PROJECT_ROOT/docker/docker-compose.yml" \
  -f "$PROJECT_ROOT/poc/docker-compose.poc.yml" \
  config --quiet

echo "Configuração da PoC preparada sem exibir credenciais."

