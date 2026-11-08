.PHONY: build test

IMAGE := paperless-ocr-service:local
TEST_IMAGE := paperless-ocr-service-test:local

build:
	docker build --tag $(IMAGE) .

test: build
	docker build --file Dockerfile.test --tag $(TEST_IMAGE) .
	docker run --rm $(TEST_IMAGE)
