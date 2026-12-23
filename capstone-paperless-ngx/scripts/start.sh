#!/usr/bin/env bash
# Sobe a stack e aguarda todos os healthchecks ficarem "healthy".
# Uso: ./scripts/start.sh [--office]
#   --office  inclui Tika e Gotenberg (ingestão de Office/e-mail).
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

require_docker
require_env

profile_args=()
if [[ "${1:-}" == "--office" ]]; then
  profile_args=(--profile office)
  export PAPERLESS_TIKA_ENABLED=1
  info "Perfil 'office' ativado (Tika + Gotenberg)."
elif [[ -n "${1:-}" ]]; then
  die "Opção desconhecida: $1. Uso: $0 [--office]"
fi

port="$(config_value PAPERLESS_PORT 8000)"
if ! service_running webserver && port_in_use "$port"; then
  die "Porta $port ocupada por outro processo. Ajuste PAPERLESS_PORT e PAPERLESS_URL no .env."
fi

info "Iniciando serviços (o primeiro boot executa migrações e pode levar ~2 min)..."
if ! compose "${profile_args[@]}" up --detach --wait --wait-timeout 300; then
  compose "${profile_args[@]}" ps
  die "Algum serviço não ficou saudável. Diagnóstico: make logs SERVICE=webserver"
fi

compose "${profile_args[@]}" ps
ok "Paperless-ngx disponível em $(local_base_url)"
echo "   Primeiro acesso? Crie o administrador: make createsuperuser"
echo "   Verificação completa:                 make healthcheck"
