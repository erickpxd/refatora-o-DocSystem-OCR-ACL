#!/usr/bin/env bash
# Para e remove os contêineres e redes, PRESERVANDO os volumes de dados.
# Para apagar também os dados, use ./scripts/clean.sh (make clean).
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

require_docker
require_env

# --profile office garante que Tika/Gotenberg também sejam removidos.
compose --profile office down --remove-orphans
ok "Serviços parados. Volumes preservados (make up para retomar)."
