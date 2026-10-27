#!/usr/bin/env bash
# Funções compartilhadas pelos scripts de operação. Uso: `source` no topo do
# script, após `set -Eeuo pipefail`.
#
# Precedência de configuração (igual à do Docker Compose):
#   variável exportada no shell  >  valor no .env  >  padrão do compose.
# Ex.: PAPERLESS_PORT=8020 ./scripts/start.sh

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMPOSE_FILE="$PROJECT_ROOT/docker/docker-compose.yml"
ENV_FILE="$PROJECT_ROOT/.env"
ENV_EXAMPLE="$PROJECT_ROOT/.env.example"

if [[ -t 1 ]]; then
  C_RESET=$'\033[0m'; C_RED=$'\033[31m'; C_GREEN=$'\033[32m'
  C_YELLOW=$'\033[33m'; C_BLUE=$'\033[34m'; C_BOLD=$'\033[1m'
else
  C_RESET=""; C_RED=""; C_GREEN=""; C_YELLOW=""; C_BLUE=""; C_BOLD=""
fi

info() { printf '%s==>%s %s\n' "$C_BLUE" "$C_RESET" "$*"; }
ok()   { printf '%s[ OK ]%s %s\n' "$C_GREEN" "$C_RESET" "$*"; }
warn() { printf '%s[WARN]%s %s\n' "$C_YELLOW" "$C_RESET" "$*" >&2; }
fail() { printf '%s[FAIL]%s %s\n' "$C_RED" "$C_RESET" "$*" >&2; }
die()  { fail "$*"; exit 1; }

# Docker Compose sempre com o mesmo arquivo e .env, de qualquer diretório.
compose() {
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"
}

require_docker() {
  command -v docker >/dev/null 2>&1 \
    || die "Docker não encontrado. Veja a seção 'Pré-requisitos' do README.md."
  docker info >/dev/null 2>&1 \
    || die "Docker Engine não está acessível (daemon parado ou usuário sem permissão)."
  docker compose version >/dev/null 2>&1 \
    || die "Plugin Docker Compose v2 não encontrado. Veja o README.md."
}

require_env() {
  [[ -f "$ENV_FILE" ]] || die ".env ausente. Execute 'make setup' (ou ./scripts/setup.sh) primeiro."
}

# Lê uma chave respeitando a precedência shell > .env > padrão informado.
config_value() {
  local key="$1" default="${2:-}" value
  value="${!key:-}"
  if [[ -z "$value" && -f "$ENV_FILE" ]]; then
    value="$(sed -n "s/^${key}=//p" "$ENV_FILE" | tail -1)"
  fi
  printf '%s' "${value:-$default}"
}

# URL local para testes a partir do host (0.0.0.0 não é endereço de destino).
local_base_url() {
  local bind port
  bind="$(config_value PAPERLESS_BIND_ADDRESS 127.0.0.1)"
  port="$(config_value PAPERLESS_PORT 8000)"
  [[ "$bind" == "0.0.0.0" ]] && bind="127.0.0.1"
  printf 'http://%s:%s' "$bind" "$port"
}

# Retorna 0 se o serviço do compose tiver contêiner em execução.
service_running() {
  [[ -n "$(compose ps --status running --quiet "$1" 2>/dev/null)" ]]
}

# Retorna 0 se algo já escuta na porta TCP local informada.
port_in_use() {
  (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null
}
