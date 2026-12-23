#!/usr/bin/env bash
# Imprime o valor de uma chave (shell > .env > padrão): ./env-value.sh CHAVE [padrão]
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
config_value "$1" "${2:-}"
