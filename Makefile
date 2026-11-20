.PHONY: build test test-image openapi openapi-check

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
RUN_EXPORT = docker run --rm --env PYTHONUSERBASE=/home/appuser/.local --user "$$(id -u):$$(id -g)" \
	--volume "$(CURDIR)/openapi.yaml:/app/openapi.yaml" \
	$(TEST_IMAGE) python /app/scripts/export_openapi.py

openapi: test-image
	$(RUN_EXPORT)

openapi-check: test-image
	$(RUN_EXPORT) --check
