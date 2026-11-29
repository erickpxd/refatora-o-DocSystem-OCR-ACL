#!/usr/bin/env bash
# Integração ponta a ponta (Issue 11): upload -> Celery/OCR -> persistência ->
# busca, em dois modos, numa stack Compose descartável (credenciais e volumes
# novos, nenhum dado do usuário tocado):
#
#   legacy      OCR_ACL_ENABLED=false  SEARCH_ACL_ENABLED=false
#               OCR do próprio Paperless; busca no índice Tantivy.
#   modernized  OCR_ACL_ENABLED=true   SEARCH_ACL_ENABLED=true
#               OCR pelo ocr-service real; busca respondida pelo Search
#               Service (fallbacks desligados: só passa se o serviço respondeu).
#
# Uso: scripts/test-e2e-upload-search.sh [pasta-de-relatório]
#      E2E_MODES="legacy" scripts/test-e2e-upload-search.sh     # um só modo
# Saída: summary.json, junit.xml e mode-*.json (+ logs) na pasta; código de
# saída != 0 se qualquer etapa de qualquer modo falhar.
# Requer Docker + Compose e os repositórios irmãos de OCR e Search.
set -Eeuo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
driver="$repo_dir/scripts/e2e_upload_search.py"
if (( $# )); then
  mkdir -p "$1"; report_dir="$(cd "$1" && pwd)"
else
  mkdir -p "$repo_dir/reports/e2e-upload-search"
  report_dir="$repo_dir/reports/e2e-upload-search"
fi
rm -f "$report_dir"/mode-*.json "$report_dir"/summary.json "$report_dir"/junit.xml \
      "$report_dir"/webserver-*.log

unset PAPERLESS_DBNAME PAPERLESS_DBUSER PAPERLESS_DBPASS OCR_SERVICE_TOKEN SEARCH_SERVICE_TOKEN
unset E2E_DJANGO_SECRET E2E_USER E2E_PASSWORD
# O Compose interpola as flags em TODA chamada (up, exec, logs, down).
export E2E_OCR_ACL=false E2E_SEARCH_ACL=false

scratch="$(mktemp -d)"
project="paperless-e2e-$(basename "$scratch" | tr -cd '[:alnum:]' | tr '[:upper:]' '[:lower:]')"
compose=(
  docker compose --project-name "$project" --env-file "$scratch/compose.env"
  -f "$repo_dir/docker/docker-compose.yml"
  -f "$repo_dir/docker/docker-compose.modernized.yml"
  -f "$repo_dir/docker/docker-compose.e2e-api.yml"
)
build_option=--build
if [[ ${E2E_PREBUILT:-0} == 1 ]]; then
  : "${LAB9_WEB_IMAGE:?}" "${LAB9_OCR_IMAGE:?}" "${LAB9_SEARCH_IMAGE:?}"
  compose+=(-f "$repo_dir/prototype/ci-cd/images.compose.yml")
  build_option=--no-build
fi

cleanup() {
  status=$?
  trap - EXIT
  "${compose[@]}" down --volumes --remove-orphans >&2 || { (( status )) || status=1; }
  rm -rf "$scratch"
  exit "$status"
}

python3 - "$scratch/compose.env" <<'PY'
import secrets, sys
from pathlib import Path

config = {"PAPERLESS_DBNAME": "paperless", "PAPERLESS_DBUSER": "paperless", "E2E_USER": "e2e-api"}
for name in ("PAPERLESS_DBPASS", "E2E_DJANGO_SECRET", "E2E_PASSWORD",
             "OCR_SERVICE_TOKEN", "SEARCH_SERVICE_TOKEN"):
    config[name] = secrets.token_hex(24)
path = Path(sys.argv[1])
path.touch(mode=0o600)
path.write_text("".join(f"{k}={v}\n" for k, v in config.items()))
PY
trap cleanup EXIT

declare -A flags=( [legacy]="false false" [modernized]="true true" )
for mode in ${E2E_MODES:-legacy modernized}; do
  [[ -n "${flags[$mode]:-}" ]] || { echo "Modo desconhecido: $mode" >&2; exit 2; }
  read -r ocr search <<<"${flags[$mode]}"
  printf '\n==> modo %s (OCR_ACL_ENABLED=%s SEARCH_ACL_ENABLED=%s)\n' "$mode" "$ocr" "$search"
  export E2E_OCR_ACL="$ocr" E2E_SEARCH_ACL="$search"
  # Recria só o que mudou (o webserver, por causa das flags); volumes ficam.
  "${compose[@]}" up --detach "$build_option" --wait --wait-timeout 240 \
      webserver ocr-service search-service
  # O driver roda dentro do webserver: mesma rede e mesmas credenciais da ACL.
  rc=0
  "${compose[@]}" exec -T webserver python - run < "$driver" \
    > "$report_dir/mode-$mode.json" || rc=$?
  if [[ ! -s "$report_dir/mode-$mode.json" ]]; then
    echo '{"passed": false, "steps": [], "error": "o driver não produziu resultado"}' \
      > "$report_dir/mode-$mode.json"
    echo "Falha: sem resultado do driver (código $rc)" >&2
  fi
  "${compose[@]}" logs --no-color --no-log-prefix webserver > "$report_dir/webserver-$mode.log"
  python3 "$driver" verify-logs "$report_dir/mode-$mode.json" \
    "$report_dir/webserver-$mode.log" --mode "$mode" || true
done

python3 "$driver" report "$report_dir"
