# ADR 0005: OCR preprocessing and layout: off by default, measured, switchable

- Status: accepted
- Context issue: improve OCR output quality: preprocessing and layout preservation

## Context

The service gave Tesseract the pixels it was sent, rendered PDF pages at a fixed 200 dpi,
joined the words with single spaces and read only the first frame of a TIFF. The
searchable PDF had never been checked. What the monolith indexes in Paperless is this
text, so each of those is a search defect: a tilted scan can come back empty, a
low-resolution one misspelled, two columns interleaved, and the second page of a TIFF
simply missing. The measurements are in [`docs/ocr-quality.md`](../ocr-quality.md).

## Decision

**Preprocessing is a pipeline in `ocr_service/preprocess.py`, Pillow only, every step off
by default.** Steps and order: resolution (`OCR_PREPROCESS_TARGET_DPI`), deskew
(`OCR_PREPROCESS_DESKEW`), grayscale, denoise, binarize. With no flag set `prepare()`
returns the very same image object, so the default is byte-for-byte the old input to
Tesseract and a flag turned off is the rollback. Nothing changes in the request contract:
the flags are process-wide, like the page and size limits.

Two images leave the pipeline. Tesseract reads the fully processed one. The searchable
PDF is built from the one after the *geometric* steps only (resolution, deskew): the
picture keeps its colours and the invisible text layer, which Tesseract derives from the
image it is handed, stays aligned with what is printed.

**Layout is a separate flag** (`OCR_TEXT_LAYOUT`, default off) because it changes the
*shape of the text* the monolith stores, not only its accuracy. It keeps Tesseract's line,
paragraph and block breaks and reads two columns one after the other, from the word boxes
(`ocr_service/layout.py`); Tesseract's own page segmentation modes were tried and do not
fix the interleaving. `OCR_TESSERACT_PSM` exposes the mode for the cases it does help, and
`OCR_PDF_RENDER_DPI` (default 200, as before) the PDF render resolution.

**Two fixes are not behind a flag**, because the old behaviour was a defect and keeping it
would be keeping data loss:

* every frame of a multi-frame TIFF is read (one at a time), merged into one searchable
  PDF and counted against the page limit; single-frame images take exactly the old code
  path and produce the same bytes;
* the searchable PDF gets its real page size. The old archive of a 2000 px scan was
  28.6 inches wide because Tesseract assumed 70 dpi; the declared resolution (or the
  render DPI) is now passed to the PDF step *only*, so the recognised text does not change.

### What the defaults are, and why

| Setting | Default | Why |
| --- | --- | --- |
| deskew, denoise, grayscale, binarize, target DPI | **off** | The change is only worth making on documents that need it; the issue requires defaults that roll back; and the corpus is synthetic, so real scans must be tried first. |
| layout | **off** | Changes the stored text's line structure. |
| PDF render DPI | **200** | The old value. 300 is better for small print and costs about twice the pixels. |
| `--psm` | unset | Tesseract's own default; no mode beat it on the corpus. |

The **recommended profile** to try on real documents is `OCR_PREPROCESS_TARGET_DPI=300`,
`OCR_PREPROCESS_DESKEW=true`, `OCR_PREPROCESS_DENOISE=true`, `OCR_TEXT_LAYOUT=true`.
Binarize is deliberately not in it: on the corpus it never beat letting Tesseract
threshold, and it hurt low-resolution pages.

### Performance

One A4 page at 300 dpi with 45 lines of text, on the machine used for the benchmark
(16-thread Ryzen 7 5700G; the container is not CPU-limited), best of three, by
`scripts/benchmark_ocr.py`-style timing of the engine:

| Setting | OCR only | With `produce_archive` | Cost of the step |
| --- | ---: | ---: | --- |
| none (before) | 1.76 s | 3.57 s | |
| deskew | 2.40 s | 4.43 s | +0.5 s (the angle search 0.3 s, the rotation 0.2 s) |
| denoise | 1.94 s | 3.77 s | +0.2 s |
| binarize | 1.67 s | 3.50 s | none measurable |
| layout | 1.76 s | 3.59 s | none (it reads data Tesseract already returned) |
| deskew + denoise + 300 dpi + layout | 2.59 s | 4.63 s | +0.8 s (+47% of the OCR time, +23% with the archive) |
| 150 dpi A4 scaled to 300 dpi | 1.84 s vs 1.23 s | | +50% (4x the pixels) |

The steps are CPU work in the request path and sit outside Tesseract's per-call timeout
(`OCR_SERVICE_TIMEOUT_SECONDS`), so nothing bounds them except the page limit. They add
to latency and cut throughput per worker by the same ratio: with the recommended profile a
50-page scanned PDF is about 40 s slower in the worst case (0.8 s x 50), which can
approach the monolith's own client timeout; lower `OCR_SERVICE_MAX_PAGES` if that matters. Scanned pages dominate: a
digital PDF with a text layer skips OCR and every step. The `ocr.preprocess` spans and
`ocr.skew_degrees` attribute make the cost visible per page (see
[tracing](../tracing.md)), and the histograms in [metrics](../metrics.md) show the effect on
`ocr_processing_duration_seconds`.

## Consequences

* Rolling out is `OCR_*` environment changes and a restart; rolling back is removing them.
  Enable on a staging copy first and compare against real documents with
  `scripts/benchmark_ocr.py` (it reads any directory with an `expected.json`).
* The settings are global. A deployment that needs deskew only for one kind of document
  cannot ask for it per request; that would need an `OcrOptions` field, hence a contract
  change, and is not done here.
* Rotation by 90 or 180 degrees is not handled: it needs Tesseract's OSD pass (the image
  has `osd` installed) and costs another OCR-sized step. Deskew searches +-10 degrees.
* Layout mode assumes at most two columns per row band; three columns are read as the
  left one and the rest. A heading that fits left of the gutter is read as the first line
  of the left column.
* A multi-frame TIFF now counts its frames against `OCR_SERVICE_MAX_PAGES` and can be
  rejected `422 too_many_pages` where it used to return its first page. That is the
  intended fix, noted in the OpenAPI contract.
* The archive's invisible text comes from a second OCR pass over the displayed picture, so
  it can differ slightly from the returned `text` when denoise or binarize helped the first.

## Alternatives considered

* **numpy / OpenCV for deskew and thresholds.** Better angle estimation (Hough, adaptive
  thresholds) and faster, but tens of megabytes of dependencies and native wheels in an
  image that otherwise has Pillow, for gains the corpus cannot show. The Pillow search
  recovers a 9 degree skew exactly and costs 0.3 s per A4 page. Revisit if real scans
  show shaded or photographed pages that a global threshold cannot handle.
* **OCRmyPDF** (with unpaper and Ghostscript). A complete pipeline, but it replaces the
  engine and the response shape, and Ghostscript was removed from the image on purpose.
* **Turning the recommended profile on by default.** It would help skewed, noisy and
  multi-column scans at once, but costs ~45% more CPU on every scanned page and changes
  stored text. That is a decision for after a staging comparison, not for a synthetic
  corpus.
* **Splitting a page into column crops and OCR-ing each.** Would also fix reading order but
  multiplies the Tesseract calls and breaks the single searchable-PDF page; reading the
  order from the word boxes of one pass costs nothing.

## Update for service 1.1.0

The cost table above is for 1.0.0, which ran Tesseract twice per page. In 1.1.0 the default
path is about 2.4x faster, so the same preprocessing is a much larger share: on A4 pages at
2 CPUs, deskew costs about +10-13% (2.6 s against 2.3 s) and the recommended profile **about +100%**
(4.8 s against 2.3 s), not the +5-7% measured in the benchmark of 1.0.0 (see
[`docs/BENCHMARK.md`](../BENCHMARK.md)). The extra comes from denoise and binarize: they make
Tesseract read a cleaned copy while the PDF is built from the original picture, two different
images, so the single-run optimisation does not apply and those pages are still recognised
twice. The defaults decision stands (everything off); the profile is still faster than the
legacy parser per page and still the one that fixes damaged scans, but the trade-off is now
"twice the default" and not "a few percent".
