#!/usr/bin/env bash
# =============================================================================
# End to end: the monolith's ACL client against this service
# =============================================================================
# Starts the service built from THIS checkout, three times (default settings; one worker and a
# tiny rate-limit budget; and the 1-second engine timeout the monolith's suite needs), and runs
# everything in e2e/ against them:
#
#   e2e/vendor/test_acl_ocr_service_interop.py   the monolith's interop suite: the contract,
#                                                error by error (13 scenarios)
#   e2e/test_service_with_acl.py                 what only exists when the two are used
#                                                together (6 scenarios)
#
# The ACL client is the snapshot in e2e/vendor (this repository's pipeline cannot clone the
# monolith; see docs/e2e-and-load.md and scripts/e2e-sync.sh to refresh it). Nothing else is
# needed: no other repository, no job token.
#
#   scripts/e2e.sh [container|process]
#
# container (default)  the service runs in Docker, built from this tree; needs Docker.
# process              the service runs as a uvicorn process from a virtualenv, for CI runners
#                      without a Docker daemon next to them; needs Tesseract (por, eng) and
#                      Poppler on the host.
#
# E2E_LIVE=1 tests against the live monolith checkout (CAPSTONE_DIR, default
# ../capstone-paperless-ngx) instead of the snapshot. Both modes install the test dependencies
# from PyPI. Exit status: 0 passed, 1 failed, 2 bad usage.
# =============================================================================

set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="${1:-container}"
WORK="$ROOT/.e2e"
IMAGE="paperless-ocr-service:e2e"
RL_BUDGET=3

info() { printf '\033[34m[e2e]\033[0m %s\n' "$*"; }
fail() { printf '\033[31m[fail]\033[0m %s\n' "$*" >&2; }

[[ "$MODE" == container || "$MODE" == process ]] || { fail "usage: $0 [container|process]"; exit 2; }

ACL_SRC="$ROOT/e2e/vendor"
INTEROP_TEST="$ROOT/e2e/vendor/test_acl_ocr_service_interop.py"
if [[ "${E2E_LIVE:-0}" == 1 ]]; then
  CAPSTONE_DIR="${CAPSTONE_DIR:-$ROOT/../capstone-paperless-ngx}"
  [[ -d "$CAPSTONE_DIR/poc/acl/src" ]] || { fail "E2E_LIVE=1 but $CAPSTONE_DIR has no poc/acl"; exit 2; }
  ACL_SRC="$(cd "$CAPSTONE_DIR/poc/acl/src" && pwd)"
  INTEROP_TEST="$(cd "$CAPSTONE_DIR/poc/tests" && pwd)/test_acl_ocr_service_interop.py"
  info "using the LIVE monolith at $CAPSTONE_DIR, not the vendored snapshot"
fi
[[ -f "$INTEROP_TEST" && -d "$ACL_SRC" ]] || { fail "vendored ACL missing: run scripts/e2e-sync.sh"; exit 2; }

mkdir -p "$WORK"
PIDS=()
CONTAINERS=()
cleanup() {
  for pid in "${PIDS[@]:-}"; do [[ -n "$pid" ]] && kill "$pid" >/dev/null 2>&1 || true; done
  for name in "${CONTAINERS[@]:-}"; do [[ -n "$name" ]] && docker rm -f "$name" >/dev/null 2>&1 || true; done
}
trap cleanup EXIT

free_port() { python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }
random_token() { od -An -N24 -tx1 /dev/urandom | tr -d ' \n'; }

wait_healthy() { # url, label
  local attempt=0
  until curl --silent --fail "$1/api/v1/ocr/health" >/dev/null 2>&1; do
    attempt=$((attempt + 1))
    [[ $attempt -ge 90 ]] && { fail "$2 did not become healthy at $1"; return 1; }
    sleep 1
  done
}

# start_service NAME PORT TOKEN [ENV=VALUE ...]  -> sets LOG_<NAME> (container:... or file:...)
start_service() {
  local name="$1" port="$2" token="$3"
  shift 3
  if [[ "$MODE" == container ]]; then
    local container="e2e-$name-$$"
    CONTAINERS+=("$container")
    local env_args=()
    for pair in "$@"; do env_args+=(--env "$pair"); done
    docker run --detach --name "$container" --publish "127.0.0.1:$port:8001" \
      --env OCR_SERVICE_TOKEN="$token" "${env_args[@]}" "$IMAGE" >/dev/null
    printf -v "LOG_$name" 'container:%s' "$container"
  else
    local workers=2
    for pair in "$@"; do [[ "$pair" == OCR_SERVICE_WORKERS=* ]] && workers="${pair#*=}"; done
    local log="$WORK/$name.log"
    : >"$log"
    env OCR_SERVICE_TOKEN="$token" PYTHONPATH="$ROOT/src" "$@" \
      "$WORK/venv/bin/python" -m uvicorn ocr_service.main:app \
      --host 127.0.0.1 --port "$port" --workers "$workers" --no-access-log >"$log" 2>&1 &
    PIDS+=("$!")
    printf -v "LOG_$name" 'file:%s' "$log"
  fi
  wait_healthy "http://127.0.0.1:$port" "service $name" || {
    local variable="LOG_$name" source
    source="${!variable}"
    if [[ "$source" == container:* ]]; then docker logs "${source#container:}" >&2; else cat "${source#file:}" >&2; fi
    return 1
  }
}

# -- the service, from this checkout -------------------------------------------------------------
if [[ "$MODE" == container ]]; then
  command -v docker >/dev/null || { fail "docker is required in container mode"; exit 1; }
  info "building the service image from this checkout"
  docker build --quiet --tag "$IMAGE" "$ROOT" >/dev/null
  info "installing the test dependencies into a virtualenv"
  python3 -m venv "$WORK/venv"
  "$WORK/venv/bin/python" -m pip install --quiet --upgrade pip
  "$WORK/venv/bin/python" -m pip install --quiet "pytest>=8.3.4" "httpx>=0.28.1" "pydantic>=2.10" "pillow>=11.1"
else
  command -v tesseract >/dev/null && command -v pdftoppm >/dev/null || {
    fail "process mode needs Tesseract (por, eng) and Poppler on the host"; exit 1; }
  info "installing the service and the test dependencies into a virtualenv"
  python3 -m venv "$WORK/venv"
  "$WORK/venv/bin/python" -m pip install --quiet --upgrade pip
  "$WORK/venv/bin/python" -m pip install --quiet --requirement "$ROOT/requirements.txt" \
    pytest==8.3.4 httpx==0.28.1
fi

port="$(free_port)"; token="$(random_token)"
rl_port="$(free_port)"; rl_token="$(random_token)"
io_port="$(free_port)"; io_token="$(random_token)"
start_service main "$port" "$token" OCR_SERVICE_WORKERS=2
start_service limited "$rl_port" "$rl_token" OCR_SERVICE_WORKERS=1 \
  OCR_RATE_LIMIT_TOKEN_REQUESTS="$RL_BUDGET" OCR_RATE_LIMIT_IP_REQUESTS=100000 \
  OCR_RATE_LIMIT_WINDOW_SECONDS=3600
# The monolith's retryable-500 test relies on Tesseract timing out on a noisy image.
start_service interop "$io_port" "$io_token" OCR_SERVICE_TIMEOUT_SECONDS=1

info "running the scenarios ($MODE)"
status=0
E2E_URL="http://127.0.0.1:$port" E2E_TOKEN="$token" E2E_LOG="$LOG_main" \
  E2E_RL_URL="http://127.0.0.1:$rl_port" E2E_RL_TOKEN="$rl_token" E2E_RL_LOG="$LOG_limited" \
  E2E_RL_BUDGET="$RL_BUDGET" E2E_ACL_SRC="$ACL_SRC" PYTHONPATH="$ACL_SRC" \
  OCR_SERVICE_URL="http://127.0.0.1:$io_port" OCR_INTEROP_TOKEN="$io_token" \
  "$WORK/venv/bin/python" -m pytest -v -p no:cacheprovider \
  "$INTEROP_TEST" "$ROOT/e2e/test_service_with_acl.py" || status=$?

if [[ $status -eq 0 ]]; then info "e2e passed"; else fail "e2e FAILED (exit $status)"; fi
[[ $status -eq 0 ]] || exit 1
