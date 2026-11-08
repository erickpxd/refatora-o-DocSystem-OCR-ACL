#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE="paperless-services-test:local"

docker build \
  --file "$PROJECT_ROOT/docker/Dockerfile.services-test" \
  --tag "$IMAGE" \
  "$PROJECT_ROOT"

docker run --rm "$IMAGE"
