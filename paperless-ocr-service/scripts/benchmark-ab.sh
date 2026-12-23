#!/usr/bin/env bash
# =============================================================================
# A/B benchmark: the monolith's legacy parser against the OCR Service (Tesseract)
# =============================================================================
# Mirrors capstone-paperless-ngx/scripts/benchmark-baseline.sh, but measures at the
# parser level (no Celery, database or upload), which isolates the OCR, and runs the SAME
# corpus through three paths, all inside the monolith's image:
#
#   legacy   Paperless-ngx 3.2.1 RasterisedDocumentParser (OCRmyPDF + Tesseract)
#   acl      AclDocumentParser calling the OCR Service (the monolith's remote path;
#            fallback disabled so that a failure is a failure)
#   service  a plain HTTP client against the OCR Service
#
# Every container gets the same CPU budget (--cpus). Phases:
#   latency     per-document latency (p50/p95), quality, CPU and memory: legacy x acl x service
#   throughput  pages/s: service workers x OMP_THREAD_LIMIT x legacy processes
#   settings    render DPI, preprocessing, OMP_THREAD_LIMIT and no-archive on the service
#
#   scripts/benchmark-ab.sh [all|latency|throughput|settings]   (default: all)
#
# Variables: BENCH_OUT, BENCH_CPUS (2), BENCH_CPUS_SCALE (4), SERVICE_IMAGE,
# PAPERLESS_IMAGE, TEST_IMAGE, BENCH_REPEAT_QUALITY (5), BENCH_REPEAT_A4 (3),
# BENCH_VARIANTS (settings phase: only these, e.g. "omp1 noarchive"), BENCH_E2 (throughput
# phase: "service" or "legacy" only), BENCH_PATHS (latency phase: e.g. "service acl"),
# BENCH_OMP (throughput phase: "unset", "1" or both).
# Results land in $BENCH_OUT/*.json; `python3 scripts/bench_report.py report $BENCH_OUT`
# renders the tables of docs/BENCHMARK.md. See that document for the method.
# =============================================================================

set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PHASE="${1:-all}"

SERVICE_IMAGE="${SERVICE_IMAGE:-paperless-ocr-service:local}"
PAPERLESS_IMAGE="${PAPERLESS_IMAGE:-paperless-ocr-acl-modernized:3.2.1}"
TEST_IMAGE="${TEST_IMAGE:-paperless-ocr-service-test:local}"
BENCH_OUT="${BENCH_OUT:-$PROJECT_ROOT/benchmark-out/$(date +%Y%m%d-%H%M%S)}"
CPUS="${BENCH_CPUS:-2}"
CPUS_SCALE="${BENCH_CPUS_SCALE:-4}"
REPEAT_QUALITY="${BENCH_REPEAT_QUALITY:-5}"
REPEAT_A4="${BENCH_REPEAT_A4:-3}"
LANGUAGE="${BENCH_LANGUAGE:-por+eng}"
# The batch: two A4 images, a 1-page and a 5-page scan (8 pages), run twice.
THROUGHPUT_DOCS="a4-eng.png,a4-por.png,a4-eng-scan-1p.pdf,a4-por-scan-5p.pdf"

NET="bench-ab-$$"
SERVICE="bench-ocr-$$"
VALKEY="bench-valkey-$$"
TOKEN="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
SECRET_KEY="benchmark-only-not-a-secret-$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"

info() { printf '\033[34m[bench]\033[0m %s\n' "$*"; }
ok() { printf '\033[32m[ ok ]\033[0m %s\n' "$*"; }
fail() { printf '\033[31m[fail]\033[0m %s\n' "$*" >&2; }

cleanup() {
  docker rm -f "$SERVICE" "$VALKEY" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT

command -v docker >/dev/null || { fail "docker is required"; exit 1; }
for image in "$SERVICE_IMAGE" "$PAPERLESS_IMAGE" "$TEST_IMAGE"; do
  docker image inspect "$image" >/dev/null 2>&1 || {
    fail "image $image not found. Build: 'make test-image' here (service and test images);"
    fail "the Paperless image is built by 'make modernized-up' in capstone-paperless-ngx."
    exit 1
  }
done

mkdir -p "$BENCH_OUT/logs" "$BENCH_OUT/corpus"
chmod 777 "$BENCH_OUT" "$BENCH_OUT/logs"
info "results: $BENCH_OUT  (cpus per container: $CPUS, scale phase: $CPUS_SCALE)"

docker network create "$NET" >/dev/null
docker run -d --rm --name "$VALKEY" --network "$NET" valkey/valkey:9-alpine >/dev/null

# -----------------------------------------------------------------------------
# Corpus (generated in the test image: it has Pillow, pypdf and a font with accents)
# -----------------------------------------------------------------------------
info "generating the corpus"
docker run --rm --user "$(id -u):$(id -g)" --env PYTHONUSERBASE=/home/appuser/.local \
  -e PROMETHEUS_MULTIPROC_DIR= -v "$PROJECT_ROOT:/work:ro" -v "$BENCH_OUT/corpus:/corpus" \
  "$TEST_IMAGE" python /work/scripts/bench_corpus.py /corpus

# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------
start_service() { # cpus workers [docker run args...]
  local cpus="$1" workers="$2"
  shift 2
  docker rm -f "$SERVICE" >/dev/null 2>&1 || true
  docker run -d --name "$SERVICE" --network "$NET" --cpus "$cpus" \
    -e OCR_SERVICE_TOKEN="$TOKEN" -e OCR_SERVICE_WORKERS="$workers" \
    -e OCR_RATE_LIMIT_ENABLED=false -e OCR_SERVICE_LOG_LEVEL=WARNING \
    "$@" "$SERVICE_IMAGE" >/dev/null
  local attempt=0
  until docker exec "$SERVICE" curl -fsS http://localhost:8001/api/v1/ocr/health >/dev/null 2>&1; do
    attempt=$((attempt + 1))
    [[ $attempt -ge 40 ]] && { fail "service did not become healthy"; docker logs "$SERVICE" >&2; exit 1; }
    sleep 1
  done
}

cgroup_cpu() { docker exec "$SERVICE" sh -c "awk '/usage_usec/{print \$2}' /sys/fs/cgroup/cpu.stat"; }
cgroup_mem_peak() { docker exec "$SERVICE" sh -c 'cat /sys/fs/cgroup/memory.peak 2>/dev/null || echo 0'; }

# Runs bench_run.py in the Paperless image. $1 label, $2 target, $3 cpus for the container,
# $4 PAPERLESS_THREADS_PER_WORKER, rest: bench_run.py arguments.
run_in_paperless() {
  local label="$1" target="$2" cpus="$3" threads="$4"
  shift 4
  info "[$label] $target"
  docker run --rm --network "$NET" --cpus "$cpus" --user "$(id -u):$(id -g)" \
    --entrypoint bash -e HOME=/tmp \
    -e PAPERLESS_REDIS="redis://$VALKEY:6379" -e PAPERLESS_SECRET_KEY="$SECRET_KEY" \
    -e PAPERLESS_DATA_DIR=/tmp/data -e PAPERLESS_MEDIA_ROOT=/tmp/media \
    -e PAPERLESS_CONSUMPTION_DIR=/tmp/consume -e PAPERLESS_THREADS_PER_WORKER="$threads" \
    -e OCR_SERVICE_TOKEN="$TOKEN" -e OCR_ACL_MAX_ATTEMPTS="${OCR_ACL_MAX_ATTEMPTS:-1}" \
    -v "$PROJECT_ROOT:/work:ro" -v "$BENCH_OUT/corpus:/corpus:ro" -v "$BENCH_OUT:/out" \
    "$PAPERLESS_IMAGE" -c "mkdir -p /tmp/data /tmp/media /tmp/consume && cd /usr/src/paperless/src && python /work/scripts/bench_run.py --target $target --corpus /corpus --label $label --language '$LANGUAGE' --endpoint http://$SERVICE:8001/api/v1/ocr/process $*" \
    2>"$BENCH_OUT/logs/$label.log" | tee -a "$BENCH_OUT/logs/$label.out"
}

# Same, and records the CPU and memory the *service* container used meanwhile.
with_service_resources() { # label, then the command
  local label="$1"
  shift
  local cpu0 cpu1
  cpu0="$(cgroup_cpu)"
  "$@"
  cpu1="$(cgroup_cpu)"
  python3 - "$BENCH_OUT/$label.service-resources.json" "$cpu0" "$cpu1" "$(cgroup_mem_peak)" <<'PY'
import json, sys
path, cpu0, cpu1, peak = sys.argv[1:]
json.dump({"cpu_seconds": (int(cpu1) - int(cpu0)) / 1e6, "memory_peak_mib": int(peak) / 2**20}, open(path, "w"))
PY
}

sequential_service() { # label, target, extra bench_run args
  local label="$1" target="$2"
  shift 2
  with_service_resources "$label-quality" run_in_paperless "$label-quality" "$target" 2 0 \
    --out "/out/$label-quality.json" --docs quality --repeat "$REPEAT_QUALITY" "$@"
  with_service_resources "$label-a4" run_in_paperless "$label-a4" "$target" 2 0 \
    --out "/out/$label-a4.json" --docs a4 --repeat "$REPEAT_A4" "$@"
}

# -----------------------------------------------------------------------------
# Phases
# -----------------------------------------------------------------------------
phase_latency() {
  info "== latency: same corpus through legacy, acl and service ($CPUS cpus each)"
  # BENCH_PATHS="service acl" re-measures only those (the legacy parser does not change)
  local paths=" ${BENCH_PATHS:-service acl legacy} "
  if [[ $paths == *" service "* || $paths == *" acl "* ]]; then
    start_service "$CPUS" 2
    [[ $paths == *" service "* ]] && sequential_service "e1-service" service
    [[ $paths == *" acl "* ]] && sequential_service "e1-acl" acl
    docker rm -f "$SERVICE" >/dev/null
  fi
  if [[ $paths == *" legacy "* ]]; then
    run_in_paperless "e1-legacy-quality" legacy "$CPUS" "$CPUS" \
      --out /out/e1-legacy-quality.json --docs quality --repeat "$REPEAT_QUALITY"
    run_in_paperless "e1-legacy-a4" legacy "$CPUS" "$CPUS" \
      --out /out/e1-legacy-a4.json --docs a4 --repeat "$REPEAT_A4"
  fi
}

phase_throughput() {
  info "== throughput: pages/s with $CPUS_SCALE cpus"
  local workers omp
  # BENCH_E2="legacy" or "service" runs only that half
  for workers in 1 2 4; do
    [[ -n "${BENCH_E2:-}" && "$BENCH_E2" != *service* ]] && break
    for omp in ${BENCH_OMP:-unset 1}; do
      local extra=()
      [[ $omp != unset ]] && extra=(-e "OMP_THREAD_LIMIT=$omp")
      start_service "$CPUS_SCALE" "$workers" "${extra[@]}"
      with_service_resources "e2-service-w$workers-omp$omp" run_in_paperless "e2-service-w$workers-omp$omp" \
        service 2 0 --out "/out/e2-service-w$workers-omp$omp.json" \
        --throughput "$THROUGHPUT_DOCS" --clients "$workers" --batch-repeat 2
    done
  done
  docker rm -f "$SERVICE" >/dev/null 2>&1 || true
  local n
  for n in 1 2 4; do # N concurrent legacy processes: the monolith's Celery workers
    [[ -n "${BENCH_E2:-}" && "$BENCH_E2" != *legacy* ]] && break
    local threads=$((CPUS_SCALE / n))
    info "[e2-legacy-p$n] $n process(es), $threads thread(s) each"
    docker run --rm --network "$NET" --cpus "$CPUS_SCALE" --user "$(id -u):$(id -g)" \
      --entrypoint bash -e HOME=/tmp \
      -e PAPERLESS_REDIS="redis://$VALKEY:6379" -e PAPERLESS_SECRET_KEY="$SECRET_KEY" \
      -e PAPERLESS_DATA_DIR=/tmp/data -e PAPERLESS_MEDIA_ROOT=/tmp/media \
      -e PAPERLESS_CONSUMPTION_DIR=/tmp/consume -e PAPERLESS_THREADS_PER_WORKER="$threads" \
      -v "$PROJECT_ROOT:/work:ro" -v "$BENCH_OUT/corpus:/corpus:ro" -v "$BENCH_OUT:/out" \
      "$PAPERLESS_IMAGE" -c "
        mkdir -p /tmp/data /tmp/media /tmp/consume && cd /usr/src/paperless/src \
          && python manage.py migrate >/dev/null 2>&1
        cpu0=\$(awk '/usage_usec/{print \$2}' /sys/fs/cgroup/cpu.stat)
        for i in \$(seq 0 $((n - 1))); do
          python /work/scripts/bench_run.py --target legacy --skip-migrate --corpus /corpus \
            --label e2-legacy-p$n --language '$LANGUAGE' --out /out/e2-legacy-p$n.json \
            --throughput '$THROUGHPUT_DOCS' --batch-repeat 2 --shard \$i/$n &
        done
        wait
        cpu1=\$(awk '/usage_usec/{print \$2}' /sys/fs/cgroup/cpu.stat)
        peak=\$(cat /sys/fs/cgroup/memory.peak 2>/dev/null || echo 0)
        printf '{\"cpu_seconds\": %s, \"memory_peak_mib\": %s}' \
          \$(awk -v a=\$cpu0 -v b=\$cpu1 'BEGIN{print (b-a)/1e6}') \$(awk -v p=\$peak 'BEGIN{print p/1048576}') \
          > /out/e2-legacy-p$n.service-resources.json" 2>"$BENCH_OUT/logs/e2-legacy-p$n.log" | tee -a "$BENCH_OUT/logs/e2-legacy-p$n.out"
  done
}

phase_settings() {
  info "== settings on the service ($CPUS cpus, 2 workers)"
  local docs="quality,a4-eng.png,a4-eng-scan-1p.pdf,a4-por-scan-5p.pdf"
  local variant
  for variant in \
    "default||" \
    "omp1|-e OMP_THREAD_LIMIT=1|" \
    "omp16|-e OMP_THREAD_LIMIT=16|" \
    "parallel1|-e OCR_PAGE_PARALLELISM=1|" \
    "omp2|-e OMP_THREAD_LIMIT=2|" \
    "dpi300|-e OCR_PDF_RENDER_DPI=300|" \
    "dpi150|-e OCR_PDF_RENDER_DPI=150|" \
    "deskew|-e OCR_PREPROCESS_DESKEW=true|" \
    "recommended|-e OCR_PREPROCESS_TARGET_DPI=300 -e OCR_PREPROCESS_DESKEW=true -e OCR_PREPROCESS_DENOISE=true -e OCR_TEXT_LAYOUT=true|" \
    "noarchive||--no-archive"; do
    local name="${variant%%|*}" rest="${variant#*|}"
    local flags="${rest%%|*}" runner_args="${rest#*|}"
    # BENCH_VARIANTS="omp1 noarchive" runs only those
    if [[ -n "${BENCH_VARIANTS:-}" && " $BENCH_VARIANTS " != *" $name "* ]]; then continue; fi
    # shellcheck disable=SC2086
    start_service "$CPUS" 2 $flags
    local selected="$docs"
    [[ $docs == quality,* ]] && selected="$(python3 - "$BENCH_OUT/corpus/manifest.json" "$docs" <<'PY'
import json, sys
manifest = json.load(open(sys.argv[1]))
names = [n for n, d in manifest.items() if d["tier"] == "quality"]
names += [n for n in sys.argv[2].split(",") if n != "quality"]
print(",".join(names))
PY
)"
    with_service_resources "e3-$name" run_in_paperless "e3-$name" service 2 0 \
      --out "/out/e3-$name.json" --docs "$selected" --repeat "$REPEAT_A4" $runner_args
  done
}

case "$PHASE" in
  latency) phase_latency ;;
  throughput) phase_throughput ;;
  settings) phase_settings ;;
  all) phase_latency; phase_throughput; phase_settings ;;
  *) fail "unknown phase '$PHASE' (all|latency|throughput|settings)"; exit 1 ;;
esac

python3 "$PROJECT_ROOT/scripts/bench_report.py" env "$BENCH_OUT" \
  --service-image "$SERVICE_IMAGE" --paperless-image "$PAPERLESS_IMAGE" --cpus "$CPUS" \
  --cpus-scale "$CPUS_SCALE" --language "$LANGUAGE"
ok "done: $BENCH_OUT"
