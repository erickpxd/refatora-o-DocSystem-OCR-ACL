#!/usr/bin/env bash
set -Eeuo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
default_artifacts="$repo_dir/prototype/reports/browser"
if (( $# )); then
  mkdir -p "$1"
  E2E_ARTIFACTS="$(cd "$1" && pwd)"
else
  mkdir -p "$default_artifacts"
  E2E_ARTIFACTS="$(mktemp -d "$default_artifacts/run.XXXXXXXXXX")"
fi
export E2E_ARTIFACTS
export E2E_UID="$(id -u)" E2E_GID="$(id -g)"
unset PAPERLESS_DBNAME PAPERLESS_DBUSER PAPERLESS_DBPASS OCR_SERVICE_TOKEN SEARCH_SERVICE_TOKEN
unset E2E_DJANGO_SECRET E2E_USER E2E_PASSWORD E2E_SEARCH_WRITE_TOKEN

# Every execution gets new credentials, a unique network and disposable volumes.
scratch="$(mktemp -d)"
project="paperless-browser-$(basename "$scratch" | tr -cd '[:alnum:]' | tr '[:upper:]' '[:lower:]')"
compose=(
  docker compose --project-name "$project" --env-file "$scratch/compose.env"
  -f "$repo_dir/docker/docker-compose.yml"
  -f "$repo_dir/docker/docker-compose.modernized.yml"
  -f "$repo_dir/docker/docker-compose.browser-e2e.yml"
  --profile browser-e2e
)

cleanup() {
  status=$?
  trap - EXIT
  "${compose[@]}" down --volumes --remove-orphans >&2 || {
    if (( status == 0 )); then status=1; fi
  }
  rm -f "$scratch/compose.env" "$scratch/webserver.log"
  rmdir "$scratch"
  exit "$status"
}

python3 - "$scratch/compose.env" <<'PY'
import secrets
import sys
from pathlib import Path

credentials = {name: secrets.token_hex(24) for name in (
    "PAPERLESS_DBPASS", "E2E_DJANGO_SECRET", "E2E_PASSWORD",
    "OCR_SERVICE_TOKEN", "SEARCH_SERVICE_TOKEN", "E2E_SEARCH_WRITE_TOKEN",
)}
config = {
    "PAPERLESS_DBNAME": "paperless", "PAPERLESS_DBUSER": "paperless",
    "E2E_USER": "browser-e2e", **credentials,
}
path = Path(sys.argv[1])
path.touch(mode=0o600)
path.write_text("".join(f"{key}={value}\n" for key, value in config.items()))
PY
trap cleanup EXIT

"${compose[@]}" build browser-e2e
"${compose[@]}" up --detach --build --wait --wait-timeout 180 webserver ocr-service search-service
"${compose[@]}" ps
"${compose[@]}" run --no-deps -T --rm browser-e2e
"${compose[@]}" logs --no-color --no-log-prefix webserver > "$scratch/webserver.log"

# Verify the actual OCR came from the service and belongs to the queued upload.
python3 - "$scratch/webserver.log" "$E2E_ARTIFACTS" <<'PY'
import json
import sys
from pathlib import Path

log, artifacts = map(Path, sys.argv[1:])
report = json.loads((artifacts / "browser-metrics.json").read_text())
task_id = report["task_id"]
for line in log.read_text().splitlines():
    if "{" not in line or task_id not in line or "acl.ocr.succeeded" not in line:
        continue
    try:
        event = json.loads(line[line.index("{"):])
    except ValueError:
        continue
    if event.get("task_id") == task_id and event.get("ocr_source") == "ocr-service":
        fields = ("timestamp", "event", "task_id", "trace_id", "ocr_source", "http_status", "latency_ms")
        evidence = {key: event.get(key) for key in fields}
        (artifacts / "browser-ocr.json").write_text(json.dumps(evidence, indent=2) + "\n")
        print(json.dumps(evidence))
        break
else:
    raise SystemExit("OCR remote success was not logged for the browser upload task")
PY
printf 'Evidências do navegador em %s\n' "$E2E_ARTIFACTS"
