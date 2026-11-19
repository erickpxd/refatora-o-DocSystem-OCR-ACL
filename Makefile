.PHONY: build test lint typecheck unit check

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

check: lint typecheck unit
