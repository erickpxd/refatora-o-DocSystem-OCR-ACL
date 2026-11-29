#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/compose.sh"

if [[ ! -f "$lab9_images" ]]; then
  printf 'Execute o pipeline ou configure LAB9_IMAGES_FILE com as três imagens.\n' >&2
  exit 1
fi
if [[ ! -f "$lab9_env" ]]; then
  python3 - "$lab9_env" <<'PY'
import os
import secrets
import sys

with open(sys.argv[1], "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as env:
    env.write("PAPERLESS_DBNAME=paperless\nPAPERLESS_DBUSER=paperless\n")
    for name in (
        "PAPERLESS_DBPASS", "PAPERLESS_SECRET_KEY", "PAPERLESS_ADMIN_PASSWORD",
        "OCR_SERVICE_TOKEN", "SEARCH_SERVICE_TOKEN", "GRAFANA_ADMIN_PASSWORD",
    ):
        env.write(f"{name}={secrets.token_hex(24)}\n")
PY
fi

"${lab9_compose[@]}" config --quiet
"${lab9_compose[@]}" run --no-deps --rm -T prometheus-tools
"${lab9_compose[@]}" up --detach --no-build --wait --wait-timeout 240
bash prototype/ci-cd/healthcheck.sh
