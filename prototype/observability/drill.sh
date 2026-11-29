#!/usr/bin/env bash
# Ensaio em uma stack do Lab 9 já inicializada por ci-cd/start.sh.
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../ci-cd/compose.sh"

output="${LAB9_DRILL_DIR:-$lab9_root/reports/lab9-drill}"
mkdir -p "$output"

echo "Criando um documento sintético e confirmando OCR + Search antes da falha."
"${lab9_compose[@]}" exec -T webserver python - run < scripts/e2e_upload_search.py \
  > "$output/baseline.json"
read -r marker document_id < <(python3 - "$output/baseline.json" <<'PY'
import json
import sys

with open(sys.argv[1]) as report:
    result = json.load(report)
assert result["passed"]
print(result["marker"], result["document_id"])
PY
)

query() {
  "${lab9_compose[@]}" exec -T webserver python - "$1" "$marker" "$document_id" <<'PY'
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

phase, marker, document_id = sys.argv[1:]
query = urllib.parse.urlencode({"text": marker})
credentials = f"{os.environ['PAPERLESS_ADMIN_USER']}:{os.environ['PAPERLESS_ADMIN_PASSWORD']}"
auth = base64.b64encode(credentials.encode()).decode()
request = urllib.request.Request(
    f"http://localhost:8000/api/documents/?{query}", headers={"Authorization": f"Basic {auth}"}
)
started = time.monotonic()
found = False
try:
    with urllib.request.urlopen(request, timeout=15) as response:
        status = response.status
        found = int(document_id) in [row["id"] for row in json.load(response)["results"]]
except urllib.error.HTTPError as error:
    status = error.code

print(json.dumps({
    "phase": phase, "status": status, "document_found": found,
    "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
}))
if phase == "outage":
    if status < 500:
        raise SystemExit("A busca deveria reportar erro enquanto o Search está parado.")
elif status != 200 or not found:
    raise SystemExit("A busca deveria localizar o documento pelo monólito.")
PY
}

capture_prometheus() {
  "${lab9_compose[@]}" exec -T webserver python - "$1" <<'PY'
import json
import sys
import time
import urllib.parse
import urllib.request

expected = sys.argv[1]
base = "http://prometheus:9090"
query = urllib.parse.urlencode({"query": 'up{job="search-service"}'})
for _ in range(15):
    with urllib.request.urlopen(f"{base}/api/v1/query?{query}", timeout=5) as response:
        result = json.load(response)["data"]["result"]
    if result and result[0]["value"][1] == expected:
        break
    time.sleep(2)
else:
    raise SystemExit(f"Prometheus não registrou up={expected} para Search.")
with urllib.request.urlopen(f"{base}/api/v1/alerts", timeout=5) as response:
    alerts = json.load(response)["data"]["alerts"]
print(json.dumps({
    "search_up": int(expected),
    "alert": next((a["state"] for a in alerts if a["labels"]["alertname"] == "SearchServiceDown"), None),
}))
PY
}

query baseline | tee "$output/probes.jsonl"
restore() { "${lab9_compose[@]}" up -d --no-build --no-deps --wait --wait-timeout 60 search-service; }
trap 'restore >&2' EXIT
"${lab9_compose[@]}" stop search-service
# Busca durante a indisponibilidade e janela opcional para a regra amadurecer.
query outage | tee -a "$output/probes.jsonl"
sleep "${LAB9_OUTAGE_SECONDS:-20}"
capture_prometheus 0 | tee "$output/prometheus-outage.json"
restore
trap - EXIT
query recovery | tee -a "$output/probes.jsonl"
capture_prometheus 1 | tee "$output/prometheus-recovery.json"

"${lab9_compose[@]}" logs --no-color --no-log-prefix --since 15m webserver ocr-service search-service \
  > "$lab9_root/logs/lab9-drill.log"
