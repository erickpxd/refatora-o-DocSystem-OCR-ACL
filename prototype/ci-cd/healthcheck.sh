#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/compose.sh"

"${lab9_compose[@]}" exec -T webserver python - <<'PY'
import json
import time
import urllib.request

checks = {
    "Paperless HTTP": ("http://localhost:8000/accounts/login/", None),
    "OCR e Tesseract": ("http://ocr-service:8001/api/v1/ocr/health", "status"),
    "Search e SQLite": ("http://search-service:8002/health", None),
    "Prometheus": ("http://prometheus:9090/-/ready", None),
    "Grafana": ("http://grafana:3000/api/health", None),
    "Loki": ("http://loki:3100/ready", None),
    "Jaeger": ("http://jaeger:16686/api/services", None),
}
for name, (url, field) in checks.items():
    for attempt in range(15):
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                if field and json.load(response).get(field) != "ok":
                    raise ValueError("engine indisponível")
                print(f"OK  {name} HTTP {response.status}", flush=True)
                break
        except (OSError, ValueError) as error:
            if attempt == 14:
                raise SystemExit(f"{name}: {error}") from error
            time.sleep(2)
PY
