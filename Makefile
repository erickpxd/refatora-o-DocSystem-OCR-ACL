.PHONY: build test lint typecheck unit check openapi openapi-check compose-check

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

check: lint typecheck openapi-check unit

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
