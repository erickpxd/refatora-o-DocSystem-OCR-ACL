#!/usr/bin/env bash
# End-to-end run: start the service with Compose, play scripts/e2e.py against it
# from a client container on the same network, write the evidence to
# docs/evidence/ (or $E2E_EVIDENCE_DIR) and always tear everything down.
#
#   make e2e
#
# Exit code: 0 when every check passed, 1 when a check failed, 2 when the
# service did not come up. Nothing is published on the host, the secrets are
# random per run, and the project name keeps it apart from a `docker compose up`
# you may have running.
set -euo pipefail

cd "$(dirname "$0")/.."

PROJECT="${E2E_PROJECT:-paperless_search_e2e}"
IMAGE="${E2E_IMAGE:-paperless-search-service-e2e:local}"
EVIDENCE_DIR="${E2E_EVIDENCE_DIR:-docs/evidence}"
CLIENT="${PROJECT}-client"

# No Python needed on the host: the CI job runs this in the docker image.
token() { head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n'; }
export SEARCH_SERVICE_READ_TOKEN="$(token)"
export SEARCH_SERVICE_WRITE_TOKEN="$(token)"
export SEARCH_SERVICE_IMAGE="$IMAGE"
export COMPOSE_PROJECT_NAME="$PROJECT"
# A burst of checks from one address must not meet the rate limiter.
export SEARCH_RATE_LIMIT_ENABLED=false

compose() { docker compose --env-file .env.example "$@"; }

cleanup() {
    status=$?
    if [ "$status" -ne 0 ] && [ "$status" -ne 1 ]; then
        compose logs --no-color search-service 2>&1 | tail -n 40 || true
    fi
    docker rm -f "$CLIENT" >/dev/null 2>&1 || true
    compose down --volumes --remove-orphans >/dev/null 2>&1 || true
    exit "$status"
}
trap cleanup EXIT

echo "== starting the service ($PROJECT)"
if ! compose up --detach --build --wait --wait-timeout 120; then
    echo "the service did not become healthy" >&2
    exit 2
fi

echo "== running the scenario"
network="${PROJECT}_backend"
docker rm -f "$CLIENT" >/dev/null 2>&1 || true
# `docker cp` instead of bind mounts: it also works when the Docker daemon is
# remote (Docker-in-Docker on CI), where the host paths do not exist.
docker create --name "$CLIENT" --network "$network" --user root \
    -e SEARCH_SERVICE_READ_TOKEN -e SEARCH_SERVICE_WRITE_TOKEN \
    "$IMAGE" python /work/scripts/e2e.py \
    --base-url http://search-service:8002 --evidence-dir /work/evidence >/dev/null
stage="$(mktemp -d)"
mkdir "$stage/evidence"
cp -r scripts tests "$stage/"
find "$stage" -name __pycache__ -prune -exec rm -rf {} +
docker cp "$stage" "$CLIENT:/work"
rm -rf "$stage"

rc=0
docker start --attach "$CLIENT" || rc=$?

mkdir -p "$EVIDENCE_DIR"
docker cp "$CLIENT:/work/evidence/." "$EVIDENCE_DIR" 2>/dev/null \
    || echo "no evidence was written" >&2
exit "$rc"
