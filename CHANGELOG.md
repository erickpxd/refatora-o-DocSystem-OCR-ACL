# Changelog

## 1.1.0

Performance release, from the findings of [`docs/BENCHMARK.md`](docs/BENCHMARK.md). The API
contract (`schema_version` 1.0) is unchanged.

- **One Tesseract run per page for text and archive.** With an archive requested the text and
  the searchable PDF come from the same recognition instead of two, which halves the OCR time of
  a document (an A4 page with an archive: 5.4 s to 2.7 s at 2 CPUs). The returned text and the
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
