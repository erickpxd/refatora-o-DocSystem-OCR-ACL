#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORKSPACE_ROOT="$(dirname "$PROJECT_ROOT")"
OCR_SERVICE_ROOT="$WORKSPACE_ROOT/paperless-ocr-service"
SEARCH_SERVICE_ROOT="$WORKSPACE_ROOT/paperless-search-service"

[[ -f "$OCR_SERVICE_ROOT/Makefile" ]] || {
  echo "Erro: clone paperless-ocr-service ausente em $OCR_SERVICE_ROOT" >&2
  exit 1
}

[[ -f "$SEARCH_SERVICE_ROOT/Makefile" ]] || {
  echo "Erro: clone paperless-search-service ausente em $SEARCH_SERVICE_ROOT" >&2
  exit 1
}

make --directory "$OCR_SERVICE_ROOT" test
make --directory "$SEARCH_SERVICE_ROOT" test
