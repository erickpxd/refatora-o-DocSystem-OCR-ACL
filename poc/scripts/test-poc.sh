#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VENV="$PROJECT_ROOT/.venv-poc"
PAPERLESS_SOURCE_DIR="${PAPERLESS_SOURCE_DIR:-$PROJECT_ROOT/../paperless-ngx-source-v3.2.1}"

[[ -f "$PAPERLESS_SOURCE_DIR/src/paperless/parsers/__init__.py" ]] || {
  echo "Erro: clone oficial v3.2.1 não encontrado em $PAPERLESS_SOURCE_DIR" >&2
  exit 1
}

python3 -m venv "$VENV"
"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet \
  --editable "$PROJECT_ROOT/poc/acl[otel]" \
  --editable "$PROJECT_ROOT/poc/search_acl[otel]" \
  --requirement "$PROJECT_ROOT/poc/ocr-mock/requirements-test.txt" \
  --requirement "$PROJECT_ROOT/poc/tests/requirements-paperless.txt"

PAPERLESS_SOURCE_DIR="$PAPERLESS_SOURCE_DIR" \
  "$VENV/bin/python" -m pytest --quiet "$PROJECT_ROOT/poc/tests"

