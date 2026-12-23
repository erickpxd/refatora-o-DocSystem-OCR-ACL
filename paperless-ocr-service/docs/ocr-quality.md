# OCR output quality: preprocessing, layout and the searchable PDF

End-user search in Paperless is only as good as the text this service returns, so this
page records what the quality settings do, measured on a fixed corpus. The decision
and the defaults are in [ADR 0005](adr/0005-ocr-preprocessing-defaults.md).

## Settings

Everything is **off by default**: with nothing set the service behaves as before, so
turning a flag off is the rollback. All variables are read at startup (an invalid value
stops the service) and logged in the `ocr quality:` line.

| Variable | Default | Effect |
| --- | --- | --- |
| `OCR_PDF_RENDER_DPI` | `200` | Resolution at which PDF pages are rendered before OCR (72-600). |
| `OCR_PREPROCESS_TARGET_DPI` | `0` (off) | Resamples an image to this resolution, **only when the file declares its own** (72-600). Runs first. |
| `OCR_PREPROCESS_DESKEW` | `false` | Finds the rotation (within 10 degrees) that levels the text lines and straightens the page. |
| `OCR_PREPROCESS_GRAYSCALE` | `false` | Tesseract reads a grayscale copy. |
| `OCR_PREPROCESS_DENOISE` | `false` | 3x3 median filter on the grayscale copy: removes speckle. |
| `OCR_PREPROCESS_BINARIZE` | `false` | Otsu black-and-white copy (implies grayscale). |
| `OCR_TEXT_LAYOUT` | `false` | Keeps line, paragraph and column structure in `text` (see below). |
| `OCR_TESSERACT_PSM` | unset | Tesseract page segmentation mode (1, 3-13); unset is Tesseract's default (3). |

Steps run in this order: DPI, deskew, grayscale, denoise, binarize. **Tesseract reads the
fully processed copy; the searchable PDF is built from the page after the *geometric*
steps only** (DPI, deskew), so colours survive and the invisible text still lines up with
the picture. Spans and the `ocr quality` log line show what ran; the engine span has
`ocr.preprocess` and `ocr.skew_degrees` (see [tracing](tracing.md)).

**Suggested profile** (what the numbers below support, to be validated on real documents
first): `OCR_PREPROCESS_TARGET_DPI=300 OCR_PREPROCESS_DESKEW=true OCR_PREPROCESS_DENOISE=true
OCR_TEXT_LAYOUT=true`. It adds about 0.8 s to an A4 page that takes 1.8 s without it.

## Multi-frame TIFF

Every frame is a page: all are read in order (one at a time, so memory stays at one page),
joined with a blank line, listed in `metadata.pages`, merged into one searchable PDF, and
counted against `OCR_SERVICE_MAX_PAGES` (a TIFF above it is `422 too_many_pages`).
`page_count` is the number of frames. Before, only the first frame was read; the corpus
TIFF shows the difference (49% of its text, then 100%). This is in the OpenAPI contract.

## The corpus

`tests/fixtures/ocr/` holds synthetic pages with known text (`expected.json`), made by
`scripts/make_fixtures.py`. Each isolates one defect that real scans have. They are
synthetic on purpose: the ground truth is exact and nothing is anyone's real document.

| Fixture | What is wrong with it |
| --- | --- |
| `clean-eng.png`, `clean-por.png` | nothing: the controls (Portuguese has the accents) |
| `skewed-eng.png` | rotated 9 degrees |
| `lowres-por.png` | 75 dpi, and the file says so |
| `noisy-eng.jpg` | uneven light, grey ink, speckle, soft focus, JPEG |
| `multicolumn-eng.png` | heading and two columns whose rows line up |
| `native-text.pdf` | a PDF with a real text layer |
| `multiframe.tiff` | three pages in one TIFF (the last one skewed) |

## Results

Measured in the Docker image (Tesseract 5.3, `por`/`eng`) by `scripts/benchmark_ocr.py`.
`conf` is the `mean_confidence` the service reports; `sim` is the word-level similarity to
the ground truth in percent (words in order, so a wrong reading order lowers it); `s` is
the best of three runs on a 16-thread desktop CPU.

| Fixture | Before (defaults) conf / sim | After conf / sim | Setting that did it |
| --- | --- | --- | --- |
| `clean-eng.png` | 95.7 / 100 | 95.7 / 100 | none needed (the suggested profile does not hurt) |
| `clean-por.png` | 95.8 / 100 | 95.8 / 100 | none needed |
| `skewed-eng.png` | no text / 0 | 95.8 / 100 | `OCR_PREPROCESS_DESKEW` |
| `lowres-por.png` | 76.7 / 89.1 | 95.6 / 100 | `OCR_PREPROCESS_TARGET_DPI=300` |
| `noisy-eng.jpg` | 70.8 / 31.0 | 91.3 / 99.0 | `OCR_PREPROCESS_DENOISE` |
| `multicolumn-eng.png` | 95.8 / 63.6 | 95.8 / 100 | `OCR_TEXT_LAYOUT` |
| `multiframe.tiff` | 95.1 / 49.0 (first frame only) | 95.1 / 100 (3 pages) | always on now |
| `native-text.pdf` | 100 / 100 | 100 / 100 | text layer, no OCR |

Qualitative notes:

* **Skew.** At 9 degrees Tesseract returns nothing at all, not bad text. Deskew
  recovers the page exactly (it estimates -9.0, the rotation the fixture was made with).
  A 3.5 degree version of the same page, tried while building the corpus, was read
  perfectly without it, so small tilts do not need the flag.
* **Resolution.** A 75 dpi page is 4x too small for Tesseract; scaling to 300 dpi
  fixes `por` accents it was mangling. It costs time (4x the pixels): about +50% on a
  150 dpi A4 page.
* **Noise.** Speckle makes Tesseract invent and drop characters; the 3x3 median removes it
  at ~0.2 s per A4 page. **Run it after the DPI step**: denoising the 75 dpi page *alone*
  drops it from 89% to 15%, because the median shreds strokes one or two pixels wide. The
  steps are ordered that way for this reason.
* **Binarize does not pay.** Alone, the global Otsu threshold helped only the noisy page
  (31% to 56%, far behind denoise at 99%), left the clean pages and the columns as they
  were, and hurt the 75 dpi page (89% to 79%). Added to denoise it never beat denoise
  alone (98.1% against 99.0% on the noisy page; 9% against 15% on the 75 dpi one without
  the DPI step). It is not in the suggested profile; it is there for scans with a hard
  black-and-white source, where it can still help.
* **Columns.** Tesseract reads the page *row by row* across the gutter, so the text
  interleaves ("Invoice processing Archive retention / Each invoice is scanned Signed
  contracts are kept...") and a search for "Each invoice is scanned" finds nothing. The
  layout mode detects the gutter from the word boxes and reads the left column, then the
  right. `OCR_TESSERACT_PSM` does not fix it (modes 1, 3, 4, 11, 12 all give the same
  order).
* **Layout changes `text`.** With `OCR_TEXT_LAYOUT=true` the text has line breaks (`\n`)
  and blank lines between paragraphs and columns instead of one line of single spaces.
  Paperless stores it as `content`; full-text search is unaffected, but the stored text
  looks different, which is why it is a flag.
* **`mean_confidence` is not quality.** It averages only the words Tesseract found: the
  skewed page has none, and the first frame of the TIFF scores 95.1 while 51% of the document
  is missing. Use it to compare settings on the *same* page, not as an accuracy figure.
  (Reading the table: confidence moves with similarity here, but only because nothing
  else changed; it is no substitute for a ground truth.)

### Full table

All fixtures x all configurations (`default` is the old behaviour; `recommended` is
`target_dpi=300, deskew, denoise, layout`; `everything` adds binarize):

| fixture | config | pages | conf | sim % | lines | s |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| clean-eng.png | default | 1 | 95.69 | 100.0 | 1 | 0.3 |
| clean-eng.png | dpi300 | 1 | 95.69 | 100.0 | 1 | 0.3 |
| clean-eng.png | binarize | 1 | 95.75 | 100.0 | 1 | 0.3 |
| clean-eng.png | denoise+binarize | 1 | 95.67 | 100.0 | 1 | 0.34 |
| clean-eng.png | deskew | 1 | 95.69 | 100.0 | 1 | 0.52 |
| clean-eng.png | denoise | 1 | 95.67 | 100.0 | 1 | 0.34 |
| clean-eng.png | layout | 1 | 95.69 | 100.0 | 5 | 0.3 |
| clean-eng.png | recommended | 1 | 95.67 | 100.0 | 5 | 0.56 |
| clean-eng.png | everything | 1 | 95.67 | 100.0 | 5 | 0.57 |
| clean-por.png | default | 1 | 95.8 | 100.0 | 1 | 0.32 |
| clean-por.png | dpi300 | 1 | 95.8 | 100.0 | 1 | 0.31 |
| clean-por.png | binarize | 1 | 95.6 | 100.0 | 1 | 0.31 |
| clean-por.png | denoise+binarize | 1 | 95.49 | 100.0 | 1 | 0.35 |
| clean-por.png | deskew | 1 | 95.8 | 100.0 | 1 | 0.52 |
| clean-por.png | denoise | 1 | 95.8 | 100.0 | 1 | 0.36 |
| clean-por.png | layout | 1 | 95.8 | 100.0 | 5 | 0.31 |
| clean-por.png | recommended | 1 | 95.8 | 100.0 | 5 | 0.57 |
| clean-por.png | everything | 1 | 95.49 | 100.0 | 5 | 0.57 |
| skewed-eng.png | default | 1 | None | 0.0 | 0 | 0.19 |
| skewed-eng.png | dpi300 | 1 | None | 0.0 | 0 | 0.19 |
| skewed-eng.png | binarize | 1 | None | 0.0 | 0 | 0.19 |
| skewed-eng.png | denoise+binarize | 1 | None | 0.0 | 0 | 0.23 |
| skewed-eng.png | deskew | 1 | 95.75 | 100.0 | 1 | 0.62 |
| skewed-eng.png | denoise | 1 | None | 0.0 | 0 | 0.23 |
| skewed-eng.png | layout | 1 | None | 0.0 | 0 | 0.19 |
| skewed-eng.png | recommended | 1 | 95.78 | 100.0 | 5 | 0.67 |
| skewed-eng.png | everything | 1 | 95.67 | 100.0 | 5 | 0.66 |
| lowres-por.png | default | 1 | 76.67 | 89.1 | 1 | 0.18 |
| lowres-por.png | dpi300 | 1 | 95.62 | 100.0 | 1 | 0.34 |
| lowres-por.png | binarize | 1 | 71.48 | 78.9 | 1 | 0.17 |
| lowres-por.png | denoise+binarize | 1 | 33.57 | 9.2 | 1 | 0.23 |
| lowres-por.png | deskew | 1 | 76.67 | 89.1 | 1 | 0.26 |
| lowres-por.png | denoise | 1 | 34.11 | 14.7 | 1 | 0.23 |
| lowres-por.png | layout | 1 | 76.67 | 89.1 | 5 | 0.18 |
| lowres-por.png | recommended | 1 | 95.56 | 100.0 | 5 | 0.62 |
| lowres-por.png | everything | 1 | 95.24 | 100.0 | 5 | 0.58 |
| noisy-eng.jpg | default | 1 | 70.84 | 31.0 | 1 | 0.24 |
| noisy-eng.jpg | dpi300 | 1 | 70.84 | 31.0 | 1 | 0.24 |
| noisy-eng.jpg | binarize | 1 | 75.57 | 55.6 | 1 | 0.29 |
| noisy-eng.jpg | denoise+binarize | 1 | 89.65 | 98.1 | 1 | 0.37 |
| noisy-eng.jpg | deskew | 1 | 70.84 | 31.0 | 1 | 0.37 |
| noisy-eng.jpg | denoise | 1 | 91.28 | 99.0 | 1 | 0.55 |
| noisy-eng.jpg | layout | 1 | 70.84 | 31.0 | 4 | 0.23 |
| noisy-eng.jpg | recommended | 1 | 91.28 | 99.0 | 5 | 0.67 |
| noisy-eng.jpg | everything | 1 | 89.65 | 98.1 | 5 | 0.49 |
| multicolumn-eng.png | default | 1 | 95.8 | 63.6 | 1 | 0.29 |
| multicolumn-eng.png | dpi300 | 1 | 95.8 | 63.6 | 1 | 0.29 |
| multicolumn-eng.png | binarize | 1 | 95.82 | 63.6 | 1 | 0.29 |
| multicolumn-eng.png | denoise+binarize | 1 | 95.84 | 63.6 | 1 | 0.34 |
| multicolumn-eng.png | deskew | 1 | 95.8 | 63.6 | 1 | 0.52 |
| multicolumn-eng.png | denoise | 1 | 95.82 | 63.6 | 1 | 0.34 |
| multicolumn-eng.png | layout | 1 | 95.8 | 100.0 | 13 | 0.31 |
| multicolumn-eng.png | recommended | 1 | 95.82 | 100.0 | 13 | 0.57 |
| multicolumn-eng.png | everything | 1 | 95.84 | 100.0 | 13 | 0.55 |
| native-text.pdf | default | 1 | 100.0 | 100.0 | 4 | 0.01 |
| multiframe.tiff | default | 3 | 95.09 | 100.0 | 3 | 1.2 |
| multiframe.tiff | dpi300 | 3 | 95.09 | 100.0 | 3 | 1.17 |
| multiframe.tiff | binarize | 3 | 94.84 | 100.0 | 3 | 1.17 |
| multiframe.tiff | denoise+binarize | 3 | 94.95 | 100.0 | 3 | 1.29 |
| multiframe.tiff | deskew | 3 | 95.36 | 100.0 | 3 | 1.98 |
| multiframe.tiff | denoise | 3 | 95.01 | 100.0 | 3 | 1.26 |
| multiframe.tiff | layout | 3 | 95.09 | 100.0 | 15 | 1.18 |
| multiframe.tiff | recommended | 3 | 95.04 | 100.0 | 15 | 2.0 |
| multiframe.tiff | everything | 3 | 94.95 | 100.0 | 15 | 2.0 |
| multiframe.tiff | first frame only (before) | 1 | 95.1 | 49.0 | 1 | 0.44 |

## Searchable PDF

`produce_archive` builds a PDF whose invisible text layer should lie on the printed
words. This was unverified; it is now checked automatically and by eye.

* **Automatically** (`tests/test_ocr_corpus.py`, `tests/pdf_alignment.py`): the PDF is
  rendered, the text layer's word boxes come from `pdftotext -bbox`, and the share of the
  page's ink inside the boxes is measured per text line. Aligned, it is 97-98%; move the
  same boxes 6 pt down and it falls to about 60%. The test requires at least 93% and a gap
  of 25 percentage points, on a clean page, a deskewed page, an upscaled page and every page of the
  TIFF.
* **By eye**: the boxes of the text layer drawn over the rendered page
  (`scripts/verify_searchable_pdf.py`).

| | |
| --- | --- |
| ![clean page](ocr-quality/clean-default.png) | ![9 degree scan, straightened](ocr-quality/skewed-deskew.png) |
| clean page, defaults | the 9 degree page with deskew: level lines, layer on them |
| ![75 dpi scan scaled to 300](ocr-quality/lowres-dpi300.png) | ![third TIFF frame, skewed 2.5 degrees](ocr-quality/multiframe-default-p3.png) |
| 75 dpi page scaled to 300 dpi, accents included | TIFF frame 3, not deskewed: the layer follows the slope |

Reading the pictures: the **left edge, the baseline and the line height of each word
sit on the printed word**; the **right edge of a box is shorter than the word**.
Tesseract draws its text with a glyph-less font whose advance widths Poppler only
approximates, so the right edges are an artefact of the checking tool; a viewer
that highlights a selection will show the same short boxes, but search and copy find
the right words at the right place. For that reason the automated check works per line.

**What the verification found, and fixed:** the archive page was 2057 x 1183 pt (28.6 in
wide) for a 2000 px scan. pytesseract hands Tesseract a PNG without a resolution and
Tesseract then assumes 70 dpi. The text layer scaled with the picture, so nothing
misaligned, but Paperless showed and printed a poster-sized page. The service now passes
`--dpi` to the PDF step only, using the file's declared resolution (or the render DPI for
PDF pages), so the page is 480 x 276 pt (6.7 x 3.8 in) as scanned. The text returned
in the response is not influenced by it. An image that declares no resolution is left
to Tesseract's guess, as before.

Two limits remain: the PDF's hidden text comes from a **second** OCR pass over the
displayed picture (which has no denoise or binarize), so it can differ slightly from
`text`; and a skewed page that is not deskewed has a text layer that slopes with it
(right, but the selection is slanted).

## Limitations

* **Rotation by 90/180 degrees is not corrected** (it would need Tesseract's OSD pass);
  an upside-down page is still unreadable. Deskew only searches +-10 degrees.
* **Deskew is a projection-profile search**: it needs text lines. A page that is mostly
  photograph or has strong ruled lines may be estimated wrongly; blank pages and ties
  give 0.
* **DPI normalization needs a declared resolution.** An image with no `dpi` is left alone,
  and so is anything within 1 dpi of the target.
* **Columns:** one gutter, two columns, in at least two rows. Three or more columns are
  read as the left column, then the rest; a table row with one wide gap stays one line.
  A short heading that fits left of the gutter is read as the first line of the left column.
* **The corpus is synthetic.** It proves each step does what it says and guards against
  regressions; it does not tell you how much your own scans gain. Try the settings on a
  sample of real documents (the benchmark script takes any `expected.json`) before
  enabling them everywhere.

## Reproducing

```bash
make test-image
docker run --rm -v "$PWD:/work:ro" -e PYTHONPATH=/work/src -e OCR_SERVICE_TOKEN=x \
  paperless-ocr-service-test:local python /work/scripts/benchmark_ocr.py
# the overlays above (writes to ./out):
mkdir -p out && docker run --rm --user "$(id -u):$(id -g)" -e PROMETHEUS_MULTIPROC_DIR= \
  --env PYTHONUSERBASE=/home/appuser/.local -v "$PWD:/work:ro" -v "$PWD/out:/out" \
  -e OCR_SERVICE_TOKEN=x paperless-ocr-service-test:local \
  python /work/scripts/verify_searchable_pdf.py /out
python scripts/make_fixtures.py   # regenerates the corpus (needs a TrueType font with accents)
```
