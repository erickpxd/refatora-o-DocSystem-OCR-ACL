#!/usr/bin/env bash
# Fumaça de observabilidade: Search Service real + Jaeger real + ACL de busca real.
# Requer Docker, o repositório irmão paperless-search-service e o venv da PoC
# (make poc-test cria .venv-poc). Não precisa do Paperless.
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="$PROJECT_ROOT/.venv-poc/bin/python"
COMPOSE=(docker compose -f "$PROJECT_ROOT/poc/docker-compose.observability-smoke.yml")

[[ -x "$PYTHON" ]] || { echo "venv da PoC ausente: rode ./poc/scripts/test-poc.sh antes." >&2; exit 1; }
[[ -d "$PROJECT_ROOT/../paperless-search-service" ]] \
  || { echo "clone paperless-search-service ao lado deste repositório." >&2; exit 1; }

search_port="${SMOKE_SEARCH_PORT:-18002}"
otlp_port="${SMOKE_OTLP_PORT:-14318}"
jaeger_port="${SMOKE_JAEGER_PORT:-16687}"

cleanup() { "${COMPOSE[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true; }
trap cleanup EXIT

"${COMPOSE[@]}" up --detach --build --wait
"$PYTHON" "$PROJECT_ROOT/scripts/trace_smoke.py" \
  --search-url "http://127.0.0.1:$search_port" \
  --otlp-url "http://127.0.0.1:$otlp_port" \
  --jaeger-url "http://127.0.0.1:$jaeger_port" \
  --token smoke-token
