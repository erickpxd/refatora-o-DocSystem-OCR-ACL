#!/usr/bin/env bash
# Starts the production image and checks that it is really serving.
#
#   scripts/smoke.sh [IMAGE]        (default: paperless-ocr-service:local)
#
# 1. the container reaches `healthy` through the image's own HEALTHCHECK;
# 2. GET /health answers 200 with status "ok" (Tesseract available) and
#    contract_version 1.0, without credentials;
# 3. POST /api/v1/ocr/process without a token is refused with 401
#    application/problem+json, so authentication is wired in the image.
set -Eeuo pipefail

IMAGE="${1:-paperless-ocr-service:local}"
NAME="ocr-smoke-$$"

cleanup() { docker rm --force "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker run --detach --name "$NAME" --env OCR_SERVICE_TOKEN=smoke-token "$IMAGE" >/dev/null

status=""
for _ in $(seq 1 30); do
  status="$(docker inspect --format '{{.State.Health.Status}}' "$NAME")"
  echo "health: $status"
  [[ "$status" == "healthy" ]] && break
  sleep 2
done
if [[ "$status" != "healthy" ]]; then
  docker logs "$NAME" >&2
  echo "smoke: the container never became healthy" >&2
  exit 1
fi

health="$(docker exec "$NAME" curl --silent --show-error --fail http://localhost:8001/health)"
echo "GET /health -> $health"
python3 - "$health" <<'PY'
import json
import sys

body = json.loads(sys.argv[1])
assert body["status"] == "ok", body
assert body["contract_version"] == "1.0", body
assert body["engine"]["available"] is True, body
PY

unauthorized="$(docker exec "$NAME" curl --silent --output /dev/null \
  --write-out '%{http_code} %{content_type}' --request POST \
  --form file=@/etc/hostname --form options='{}' \
  http://localhost:8001/api/v1/ocr/process)"
echo "POST /api/v1/ocr/process (no token) -> $unauthorized"
[[ "$unauthorized" == "401 application/problem+json" ]] || {
  echo "smoke: expected 401 application/problem+json" >&2
  exit 1
}
echo "smoke: ok"
