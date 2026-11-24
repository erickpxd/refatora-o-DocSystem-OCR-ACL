#!/usr/bin/env bash
# =============================================================================
# End to end: the monolith's real ACL client against this service
# =============================================================================
# Two parts, both must pass (the exit status is non-zero if either fails):
#
#   1. interop   the monolith's own suite (capstone-paperless-ngx/poc/tests/
#                test_acl_ocr_service_interop.py): the contract, error by error, the real ACL
#                client over real HTTP against the real service built from THIS checkout.
#   2. extras    e2e/test_service_with_acl.py: what only exists when the two are used together:
#                request ids that find the request in the service log, the rate limit as the
#                ACL experiences it, scanned PDF and multi-frame TIFF, concurrent ACL clients.
#
#   scripts/e2e.sh [container|process]
#
# container (default)  the service runs in Docker (built from this tree); needs Docker.
# process              the service runs as a uvicorn process from a virtualenv, for CI runners
#                      without a Docker daemon next to them; needs Tesseract (por, eng) and
#                      Poppler on the host.
#
# The monolith is found at CAPSTONE_DIR (default ../capstone-paperless-ngx). If it is not there
# and CAPSTONE_GIT_URL is set, it is cloned (CAPSTONE_REF, default develop) into .e2e/capstone.
# Exit status: 0 passed, 1 a check failed, 2 bad usage, 3 the monolith could not be obtained (a
# missing prerequisite, not a failing test: CI treats it as a warning).
# E2E_PART=interop|extras runs one part only. Both parts install the ACL from the monolith
# into a virtualenv, so they need network access to PyPI.
# =============================================================================

set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="${1:-container}"
PART="${E2E_PART:-all}"
WORK="$ROOT/.e2e"
CAPSTONE_DIR="${CAPSTONE_DIR:-$ROOT/../capstone-paperless-ngx}"
CAPSTONE_REF="${CAPSTONE_REF:-develop}"
IMAGE="paperless-ocr-service:interop"
RL_BUDGET=3

info() { printf '\033[34m[e2e]\033[0m %s\n' "$*"; }
fail() { printf '\033[31m[fail]\033[0m %s\n' "$*" >&2; }

[[ "$MODE" == container || "$MODE" == process ]] || { fail "usage: $0 [container|process]"; exit 2; }
[[ "$PART" == all || "$PART" == interop || "$PART" == extras ]] || { fail "E2E_PART is all|interop|extras"; exit 2; }

if [[ ! -d "$CAPSTONE_DIR/poc/acl" ]]; then
  if [[ -n "${CAPSTONE_GIT_URL:-}" ]]; then
    info "cloning the monolith ($CAPSTONE_REF) into $WORK/capstone"
    rm -rf "$WORK/capstone"
    mkdir -p "$WORK"
    git clone --quiet --depth 1 --branch "$CAPSTONE_REF" "$CAPSTONE_GIT_URL" "$WORK/capstone" || {
      fail "could not clone the monolith (branch $CAPSTONE_REF): is this project's job token"
      fail "allowed in capstone-paperless-ngx > Settings > CI/CD > Job token permissions?"
      exit 3
    }
    CAPSTONE_DIR="$WORK/capstone"
  else
    fail "capstone-paperless-ngx not found at $CAPSTONE_DIR."
    fail "Check it out next to this repository, set CAPSTONE_DIR, or set CAPSTONE_GIT_URL."
    exit 3
  fi
fi
CAPSTONE_DIR="$(cd "$CAPSTONE_DIR" && pwd)"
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
      "$WORK/service-venv/bin/python" -m uvicorn ocr_service.main:app \
      --host 127.0.0.1 --port "$port" --workers "$workers" --no-access-log >"$log" 2>&1 &
    PIDS+=("$!")
    printf -v "LOG_$name" 'file:%s' "$log"
  fi
  wait_healthy "http://127.0.0.1:$port" "service $name" || {
    local variable="LOG_$name" source
    source="${!variable}"
    [[ "$source" == container:* ]] && docker logs "${source#container:}" >&2 || cat "${source#file:}" >&2
    return 1
  }
}

prepare_service() {
  if [[ "$MODE" == container ]]; then
    command -v docker >/dev/null || { fail "docker is required in container mode"; exit 1; }
    info "building the service image from this checkout"
    docker build --quiet --tag "$IMAGE" "$ROOT" >/dev/null
  else
    command -v tesseract >/dev/null && command -v pdftoppm >/dev/null || {
      fail "process mode needs Tesseract (por, eng) and Poppler on the host"; exit 1; }
    info "installing the service into a virtualenv"
    python3 -m venv "$WORK/service-venv"
    "$WORK/service-venv/bin/python" -m pip install --quiet --upgrade pip
    "$WORK/service-venv/bin/python" -m pip install --quiet --requirement "$ROOT/requirements.txt"
  fi
}

status=0
prepare_service

if [[ "$PART" == all || "$PART" == interop ]]; then
  info "part 1/2: the monolith's interop suite against this service ($MODE)"
  # The script builds the service itself from OCR_SERVICE_DIR (container) or from its
  # requirements (process) and starts it with the 1-second engine timeout its tests need.
  OCR_SERVICE_DIR="$ROOT" "$CAPSTONE_DIR/poc/scripts/test-ocr-interop.sh" "$MODE" || {
    fail "interop suite failed"; status=1; }
fi

if [[ "$PART" == all || "$PART" == extras ]]; then
  info "part 2/2: end-to-end scenarios of this repository with the real ACL client"
  python3 -m venv "$WORK/venv"
  "$WORK/venv/bin/python" -m pip install --quiet --upgrade pip
  "$WORK/venv/bin/python" -m pip install --quiet --editable "$CAPSTONE_DIR/poc/acl" pytest pillow
  port="$(free_port)"; token="$(random_token)"
  rl_port="$(free_port)"; rl_token="$(random_token)"
  start_service main "$port" "$token" OCR_SERVICE_WORKERS=2
  start_service limited "$rl_port" "$rl_token" OCR_SERVICE_WORKERS=1 \
    OCR_RATE_LIMIT_TOKEN_REQUESTS="$RL_BUDGET" OCR_RATE_LIMIT_IP_REQUESTS=100000 \
    OCR_RATE_LIMIT_WINDOW_SECONDS=3600
  E2E_URL="http://127.0.0.1:$port" E2E_TOKEN="$token" E2E_LOG="$LOG_main" \
    E2E_RL_URL="http://127.0.0.1:$rl_port" E2E_RL_TOKEN="$rl_token" E2E_RL_LOG="$LOG_limited" \
    E2E_RL_BUDGET="$RL_BUDGET" \
    "$WORK/venv/bin/python" -m pytest -v -p no:cacheprovider "$ROOT/e2e" || {
      fail "end-to-end scenarios failed"; status=1; }
fi

if [[ $status -eq 0 ]]; then info "e2e passed"; else fail "e2e FAILED"; fi
exit "$status"
