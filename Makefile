.PHONY: build test test-image openapi openapi-check interop lint typecheck unit check smoke benchmark e2e load

IMAGE := paperless-ocr-service:local
TEST_IMAGE := paperless-ocr-service-test:local

build:
	docker build --tag $(IMAGE) .

test-image: build
	docker build --file Dockerfile.test --tag $(TEST_IMAGE) .

test: test-image
	docker run --rm $(TEST_IMAGE)

# openapi.yaml is generated from the FastAPI app (never edit it by hand). It
# runs in the test image as the host user so the file does not end up root-owned.
RUN_EXPORT = docker run --rm --env PYTHONUSERBASE=/home/appuser/.local --env PROMETHEUS_MULTIPROC_DIR= --user "$$(id -u):$$(id -g)" \
	--volume "$(CURDIR)/openapi.yaml:/app/openapi.yaml" \
	$(TEST_IMAGE) python /app/scripts/export_openapi.py

openapi: test-image
	$(RUN_EXPORT)

openapi-check: test-image
	$(RUN_EXPORT) --check

# Cross-repo interop: the real ACL client (capstone-paperless-ngx) against this
# service, built and run in Docker. Set CAPSTONE_DIR if it is not a sibling.
CAPSTONE_DIR ?= $(CURDIR)/../capstone-paperless-ngx

interop:
	OCR_SERVICE_DIR="$(CURDIR)" "$(CAPSTONE_DIR)/poc/scripts/test-ocr-interop.sh"

# Local equivalents of the CI jobs. Install the tools with:
#   pip install -r requirements.txt -r requirements-test.txt -r requirements-lint.txt
lint:
	python -m ruff check .
	python -m ruff format --check .

typecheck:
	python -m mypy

# Needs Tesseract and Poppler on the host for the engine-backed paths; `make test`
# runs the same suite inside the production image instead.
unit:
	python -m pytest -q

check: lint typecheck unit

# Starts the production image and checks its HEALTHCHECK, /health and auth.
smoke: build
	scripts/smoke.sh $(IMAGE)

# A/B benchmark against the monolith's legacy parser (about an hour; needs the Paperless
# image built by the monolith, see docs/BENCHMARK.md). PHASE=latency|throughput|settings.
PHASE ?= all
benchmark: test-image
	scripts/benchmark-ab.sh $(PHASE)

# End to end with the monolith's real ACL client (needs the sibling checkout, see
# docs/e2e-and-load.md). E2E_MODE=container (Docker, default) or process (no Docker daemon).
E2E_MODE ?= container
e2e:
	scripts/e2e.sh $(E2E_MODE)

# Load and concurrency smoke test; PROFILE=smoke|full|ratelimit|all. Results in
# loadtest-results/ (LOAD_OUT), a non-zero exit if any check fails.
PROFILE ?= smoke
load: test-image
	scripts/load.sh $(PROFILE)
