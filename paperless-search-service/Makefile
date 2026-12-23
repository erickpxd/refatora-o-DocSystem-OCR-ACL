.PHONY: build test lint typecheck unit check openapi openapi-check compose-check load-smoke load coverage e2e

IMAGE := paperless-search-service:local
TEST_IMAGE := paperless-search-service-test:local

build:
	docker build --tag $(IMAGE) .

test: build
	docker build --file Dockerfile.test --tag $(TEST_IMAGE) .
	docker run --rm $(TEST_IMAGE)

# Local equivalents of the CI jobs. Install the tools with:
#   pip install -r requirements.txt -r requirements-test.txt -r requirements-lint.txt
lint:
	python -m ruff check .
	python -m ruff format --check .

typecheck:
	python -m mypy

unit:
	python -m pytest -q

# Tests plus the coverage gate (fail_under in pyproject.toml); writes coverage.xml
# and htmlcov/ like the CI job.
coverage:
	python -m pytest -q --cov --cov-report=term-missing --cov-report=xml --cov-report=html

check: lint typecheck openapi-check coverage

# End-to-end scenario against the Compose service (needs docker compose): seeds,
# queries, plays create/update/delete from a simulated monolith, rolls back and
# writes docs/evidence/. Exits non-zero when a contract check fails.
e2e:
	./scripts/e2e.sh

# Short concurrent query + backfill profile (a few seconds); fails on errors or a
# runaway p95. `make load` runs the full profile whose baseline is recorded in
# docs/load-testing.md.
load-smoke:
	PYTHONPATH=src python benchmarks/load_test.py --docs 500 --query-clients 8 \
		--backfill-clients 1 --duration 5 --max-error-rate 0.01 --max-p95-ms 2000

load:
	PYTHONPATH=src python benchmarks/load_test.py

# openapi.yaml is generated from the FastAPI app (never edit it by hand).
openapi:
	PYTHONPATH=src python scripts/export_openapi.py

openapi-check:
	PYTHONPATH=src python scripts/export_openapi.py --check

# Same validation as the CI `compose-config` job (needs the docker compose plugin).
compose-check:
	docker compose --env-file .env.example config --quiet
	docker compose --env-file .env.example -f docker-compose.yml -f docker-compose.debug.yml config --quiet
	docker compose --env-file .env.example -f docker-compose.yml -f docker-compose.tracing.yml config --quiet
