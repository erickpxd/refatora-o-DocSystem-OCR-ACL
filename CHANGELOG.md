# Changelog

## Unreleased

- **A busy worker still answers health checks.** The OCR ran inside the route on the worker's event
  loop, so while a worker recognised a document it could answer nothing: under a burst of 3-page
  scans 5 of 6 `/health` probes missed the container's own 3 s timeout, and the `HEALTHCHECK`
  would have marked a working container unhealthy. The engine now runs in a thread, with one
  document at a time per worker (`OCR_WORKER_CONCURRENCY`, default 1, so the CPU model and the
  measured throughput are unchanged). Found by the new load test.
- **`make e2e`** (the monolith's ACL client against this checkout, 13 + 6 scenarios, from a
  vendored snapshot in `e2e/vendor` so that it needs no other repository) and
  **`make load`** (concurrency smoke test with liveness, metrics and worker-crash checks), with
  `e2e` and `load` CI jobs. See `docs/e2e-and-load.md`.

Fixes found while writing the test suite (see `docs/ci.md`, "Tests and the coverage gate").

- **A corrupt image no longer becomes a retryable `500`.** A damaged TIFF made Pillow raise a bare
  `TypeError` ("Missing dimensions"), which escaped the engine and answered `500 engine_error`
  with `retryable: true`, so the monolith retried a document that can never succeed. Any decoding
  failure of the image (or of one frame of a multi-frame TIFF) is now `422 invalid_document`;
  only running out of memory is still the service's fault.
- **A partly unknown `language` is reported.** `por+klingon` used to be read as `por` silently;
  the response now carries the warning `Idioma(s) 'klingon' não instalados; usando 'por'`.
  `osd` (Tesseract's orientation model, listed with the languages) is no longer accepted as one.
- **`/redoc` and `/docs/oauth2-redirect` are off.** They answered `401` next to an open `/docs`.
  `/docs` (Swagger UI), `/openapi.json` and the health endpoints are unchanged.
- **Tests and tooling:** `pytest-cov` with a coverage gate of 95% (statements and branches of
  `src/ocr_service`) enforced by `make test` and so by CI; real-engine smoke tests through the
  HTTP API; an error-code matrix; `pytest-asyncio` removed (there are no async tests); `httpx`
  removed from the production image (only the tests use it).

## 1.1.0

Performance release, from the findings of [`docs/BENCHMARK.md`](docs/BENCHMARK.md). The API
contract (`schema_version` 1.0) is unchanged. Measured against 1.0.0 at 2 CPUs: an A4 page
5.6 s to 2.3 s, a 5-page scan 27.8 s to 7.6 s, an 8-page scan 41.2 s to 9.6 s, CPU per page
4.0 s to 1.0 s, and 2.3-2.9x the throughput at 4 CPUs; peak memory about 40% higher.

- **One Tesseract run per page for text and archive.** With an archive requested the text and
  the searchable PDF come from the same recognition instead of two, which halves the OCR time of
  a document. The returned text and the
  PDF's text layer are now the same words. With denoise or binarize on, the text still comes
  from the cleaned copy and the PDF from the picture, so those still take two runs.
- **Pages of a document are read in parallel** (`OCR_PAGE_PARALLELISM`, default automatic: the
  CPUs the container may use, up to 8; `1` is the old sequential behaviour). Order, the merged
  PDF and the page limit are unchanged.
- **`OMP_THREAD_LIMIT=1` is the image default.** Tesseract started one thread per host core
  whatever the container's CPU quota.
- **`OCR_SERVICE_WORKERS`** sets the uvicorn workers (default 2, as before).
- A failed archive no longer risks the text: if the combined run fails the page is read again
  without it and the response carries a warning.
- The declared resolution now also reaches the recognition of an archived document (it used to
  reach only the PDF step). Text can differ slightly from a text-only request on damaged scans
  (a noisy 300 dpi JPEG: 31.3% against 31.0% word similarity); on the corpus, never for the worse.

## 1.0.0

First release: Tesseract OCR service for the monolith's ACL, with authentication, upload and
rate limits, structured logs, metrics, tracing, optional preprocessing and layout.
