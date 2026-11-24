#!/usr/bin/env bash
# =============================================================================
# Load and concurrency smoke test of the OCR service, in Docker
# =============================================================================
# Starts the service image with realistic limits (2 CPUs, 2 uvicorn workers), drives it with
# scripts/loadtest.py from the test image, and adds the checks only the host can make:
#
#   * the worker processes are the SAME after the load (uvicorn respawns a crashed worker
#     silently, so a crash would otherwise pass unnoticed);
#   * the container did not restart and was not OOM-killed;
#   * CPU seconds and peak memory used, recorded in the report.
#
#   scripts/load.sh [smoke|full|ratelimit|all]      (default: smoke)
#
# Needs the two images (`make test-image` builds both) and nothing else. Variables: LOAD_OUT
# (default ./loadtest-results), LOAD_CPUS (2), LOAD_WORKERS (2), LOAD_MAX_P95 (seconds; unset
# = record only), SERVICE_IMAGE, TEST_IMAGE. Exit status is non-zero if any check fails.
# `all` runs smoke and ratelimit. Results: $LOAD_OUT/loadtest-<profile>.{json,md}.
# =============================================================================

set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROFILE="${1:-smoke}"
SERVICE_IMAGE="${SERVICE_IMAGE:-paperless-ocr-service:local}"
TEST_IMAGE="${TEST_IMAGE:-paperless-ocr-service-test:local}"
OUT="${LOAD_OUT:-$PROJECT_ROOT/loadtest-results}"
CPUS="${LOAD_CPUS:-2}"
WORKERS="${LOAD_WORKERS:-2}"
NET="load-$$"
SERVICE="load-ocr-$$"
TOKEN="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
RATELIMIT_BUDGET=10

info() { printf '\033[34m[load]\033[0m %s\n' "$*"; }
fail() { printf '\033[31m[fail]\033[0m %s\n' "$*" >&2; }

cleanup() {
  docker rm -f "$SERVICE" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT

command -v docker >/dev/null || { fail "docker is required"; exit 1; }
for image in "$SERVICE_IMAGE" "$TEST_IMAGE"; do
  docker image inspect "$image" >/dev/null 2>&1 || { fail "image $image not found: run 'make test-image'"; exit 1; }
done
mkdir -p "$OUT"
docker network create "$NET" >/dev/null

worker_pids() { # python processes of the container: the server and its workers
  docker top "$SERVICE" -eo pid,args | awk 'NR>1 && /python/ && !/tesseract/ {print $1}' | sort -n | tr '\n' ' '
}
cgroup() { docker exec "$SERVICE" sh -c "$1" 2>/dev/null || echo 0; }

run_profile() { # profile, then extra service env args
  local profile="$1"
  shift
  info "profile $profile: service with $CPUS CPUs and $WORKERS workers"
  docker rm -f "$SERVICE" >/dev/null 2>&1 || true
  docker run -d --name "$SERVICE" --network "$NET" --cpus "$CPUS" \
    -e OCR_SERVICE_TOKEN="$TOKEN" -e OCR_SERVICE_WORKERS="$WORKERS" \
    -e OCR_SERVICE_LOG_LEVEL=WARNING "$@" "$SERVICE_IMAGE" >/dev/null
  local attempt=0
  until docker exec "$SERVICE" curl -fsS http://localhost:8001/api/v1/ocr/health >/dev/null 2>&1; do
    attempt=$((attempt + 1))
    [[ $attempt -ge 40 ]] && { fail "service did not become healthy"; docker logs "$SERVICE" >&2; return 1; }
    sleep 1
  done
  sleep 2
  local pids_before pids_after cpu0 cpu1 rc=0
  pids_before="$(worker_pids)"
  cpu0="$(cgroup "awk '/usage_usec/{print \$2}' /sys/fs/cgroup/cpu.stat")"
  local meta
  meta="{\"cpus\": $CPUS, \"workers\": $WORKERS, \"image\": \"$SERVICE_IMAGE\"}"
  local limits=()
  [[ -n "${LOAD_MAX_P95:-}" ]] && limits=(--max-p95 "$LOAD_MAX_P95")

  # No bind mount: under docker-in-docker a mount resolves on the daemon's filesystem, not on
  # the job's. The client writes inside its container and the results are copied out.
  local client="load-client-$$"
  docker run --name "$client" --network "$NET" -e PROMETHEUS_MULTIPROC_DIR= "$TEST_IMAGE" \
    python /app/scripts/loadtest.py --url "http://$SERVICE:8001" --token "$TOKEN" \
    --profile "$profile" --out /tmp/out --meta "$meta" --workers "$WORKERS" \
    --budget "$RATELIMIT_BUDGET" "${limits[@]}" || rc=$?
  docker cp "$client:/tmp/out/." "$OUT/" >/dev/null 2>&1 || { fail "no results from the client"; rc=1; }
  docker rm -f "$client" >/dev/null 2>&1 || true

  pids_after="$(worker_pids)"
  cpu1="$(cgroup "awk '/usage_usec/{print \$2}' /sys/fs/cgroup/cpu.stat")"
  local peak state problems=()
  peak="$(cgroup 'cat /sys/fs/cgroup/memory.peak')"
  state="$(docker inspect -f '{{.RestartCount}} {{.State.Running}} {{.State.OOMKilled}}' "$SERVICE")"
  [[ "$pids_before" == "$pids_after" ]] || problems+=("worker processes changed: [$pids_before] -> [$pids_after] (a worker crashed and was respawned)")
  [[ "$state" == "0 true false" ]] || problems+=("container state (restarts running oom): $state")

  python3 - "$OUT/container-$profile.json" "$cpu0" "$cpu1" "$peak" "$pids_before" "$pids_after" "$state" "${problems[@]:-}" <<'PY'
import json, sys
path, cpu0, cpu1, peak, before, after, state, *problems = sys.argv[1:]
json.dump({
    "cpu_seconds": (int(cpu1) - int(cpu0)) / 1e6,
    "memory_peak_mib": int(peak) / 2**20,
    "pids_before": before.split(), "pids_after": after.split(),
    "state": state, "problems": [p for p in problems if p],
}, open(path, "w"), indent=1)
PY
  printf 'container: cpu %.1f s, peak memory %.0f MiB, workers %s\n' \
    "$(awk -v a="$cpu0" -v b="$cpu1" 'BEGIN{print (b-a)/1e6}')" \
    "$(awk -v p="$peak" 'BEGIN{print p/1048576}')" "$pids_after"
  for p in "${problems[@]:-}"; do [[ -n "$p" ]] && { fail "$p"; rc=1; }; done
  return "$rc"
}

status=0
case "$PROFILE" in
  smoke | full)
    run_profile "$PROFILE" -e OCR_RATE_LIMIT_ENABLED=false || status=1
    ;;
  ratelimit)
    run_profile ratelimit -e OCR_RATE_LIMIT_TOKEN_REQUESTS="$RATELIMIT_BUDGET" \
      -e OCR_RATE_LIMIT_IP_REQUESTS=100000 -e OCR_RATE_LIMIT_WINDOW_SECONDS=3600 || status=1
    ;;
  all)
    run_profile smoke -e OCR_RATE_LIMIT_ENABLED=false || status=1
    run_profile ratelimit -e OCR_RATE_LIMIT_TOKEN_REQUESTS="$RATELIMIT_BUDGET" \
      -e OCR_RATE_LIMIT_IP_REQUESTS=100000 -e OCR_RATE_LIMIT_WINDOW_SECONDS=3600 || status=1
    ;;
  *) fail "unknown profile '$PROFILE' (smoke|full|ratelimit|all)"; exit 2 ;;
esac
[[ $status -eq 0 ]] && info "load test passed: results in $OUT" || fail "load test FAILED (see $OUT)"
exit "$status"
