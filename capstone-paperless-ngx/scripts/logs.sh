#!/usr/bin/env bash
# Acompanha os logs (Ctrl+C encerra apenas a visualização).
# Uso: ./scripts/logs.sh [serviço...]   ex.: ./scripts/logs.sh webserver
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

require_docker
require_env

# Aceita um servico opcional, por exemplo: ./scripts/logs.sh webserver
compose --profile office logs --follow --tail=100 "$@"
