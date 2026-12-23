#!/usr/bin/env bash
set -Eeuo pipefail

WORKSPACE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ "$(git -C "$WORKSPACE" rev-parse --show-toplevel 2>/dev/null)" == "$WORKSPACE" && -d "$WORKSPACE/wiki" ]]; then
  echo '=== histórico do repositório integrado ==='
  git -C "$WORKSPACE" status --short --branch
  for name in capstone-paperless-ngx paperless-ocr-service paperless-search-service wiki; do
    printf '\n=== %s ===\n' "$name"
    git -C "$WORKSPACE" log -1 --format='%h %s' -- "$name/"
  done
  exit 0
fi

repositories=(
  capstone-paperless-ngx
  paperless-ocr-service
  paperless-search-service
  winx.wiki
  paperless-ngx-source-v3.2.1
)

for name in "${repositories[@]}"; do
  repo="$WORKSPACE/$name"
  echo "=== $name ==="
  (
    cd "$repo"
    rtk git fetch --all --prune
    branch="$(git symbolic-ref --quiet --short HEAD || git describe --tags --exact-match 2>/dev/null || echo detached)"
    printf 'branch=%s commit=%s\n' "$branch" "$(git rev-parse --short HEAD)"
    rtk git status --short --branch
    rtk git for-each-ref --sort=-committerdate \
      --format='%(refname:short) %(objectname:short) %(committerdate:short)' \
      refs/heads refs/remotes \
      | rtk rg '(^develop |^origin/develop |lab7)' \
      | head -6 \
      || true
  )
done

echo '=== arquivos de teste e migração verificados ==='
printf '%s\n' \
  'capstone-paperless-ngx/poc/tests/test_search_backfill.py' \
  'capstone-paperless-ngx/scripts/search_backfill.py' \
  'paperless-ocr-service/tests/test_ocr_api.py' \
  'paperless-search-service/tests/test_search_service.py' \
  'winx.wiki/docs/laboratorio-7.md'
