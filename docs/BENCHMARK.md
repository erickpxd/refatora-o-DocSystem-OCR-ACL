# Benchmark: OCR Service against the monolith's legacy OCR

Taken on 2026-11-24 for the A/B comparison the migration needs: the same documents through
the parser the monolith has always used and through the OCR Service, measuring latency,
confidence, throughput, quality and what each costs in CPU and memory. Everything below
comes from `scripts/benchmark-ab.sh`; the raw results are in
[`benchmark/2026-11-24/`](benchmark/2026-11-24/), so every number can be recomputed with
`python3 scripts/bench_report.py report docs/benchmark/2026-11-24`.

## Version 1.1.0: the recommendations applied

The first run (version 1.0.0, below) ended with recommendations. Service 1.1.0 applies the
ones that belong to this repository, and everything was measured again on the same machine
with the same corpus, CPU budgets and method (the legacy parser did not change, so its
numbers are the originals). Raw data: [`benchmark/2026-11-24-v1.1.0/`](benchmark/2026-11-24-v1.1.0/)
(service image `6ef65e29d608`, commit `cb80e06`); the 1.0.0 data stays in
[`benchmark/2026-11-24/`](benchmark/2026-11-24/).

| Change | What it does | Setting |
| --- | --- | --- |
| **One Tesseract run per page** | With an archive requested, the text and the searchable PDF come from the same recognition instead of two. | automatic; two runs remain only when denoise or binarize make the text come from a different image than the PDF |
| **Pages in parallel** | The pages of one document are read concurrently, in order, bounded to twice the parallelism in flight. | `OCR_PAGE_PARALLELISM` (default: the CPUs the container may use, at most 8; `1` is the old behaviour) |
| **`OMP_THREAD_LIMIT=1`** | One OpenMP thread per Tesseract process, instead of one per host core. | image default, overridable |
| `OCR_SERVICE_WORKERS` | Worker count (default 2, unchanged). | already in 1.0.0's benchmark |

Not applied here, because it lives in the monolith's repository: raising
`OCR_ACL_TIMEOUT_SECONDS`. It is no longer urgent (see below).

### Latency (E1, 2 CPUs, one document at a time)

| document | pages | legacy p50 s | service 1.0.0 p50 s | service 1.1.0 p50 s | speed-up | 1.1.0 against legacy |
| --- | --- | --- | --- | --- | --- | --- |
| `a4-eng.png` | 1 | 6.43 | 5.57 | 2.34 | 2.4x | faster (-64 %) |
| `a4-por.png` | 1 | 6.78 | 5.91 | 2.49 | 2.4x | faster (-63 %) |
| `a4-eng-scan-1p.pdf` | 1 | 6.58 | 5.26 | 2.30 | 2.3x | faster (-65 %) |
| `a4-por-scan-5p.pdf` | 5 | 19.80 | 27.84 | 7.61 | 3.7x | faster (-62 %) |
| `a4-eng-scan-8p.pdf` | 8 | 25.99 | 41.24 | 9.61 | 4.3x | faster (-63 %) |
| `a4-eng-native-1p.pdf` | 1 | 0.58 | 0.02 | 0.02 | 1.2x | faster (-97 %) |
| `a4-por-native-10p.pdf` | 10 | 0.90 | 0.05 | 0.05 | 1.1x | faster (-95 %) |
| `clean-eng.png` | 1 | 2.13 | 1.00 | 0.49 | 2.1x | faster (-77 %) |
| `clean-por.png` | 1 | 2.19 | 1.00 | 0.47 | 2.1x | faster (-79 %) |
| `skewed-eng.png` | 1 | 3.79 | 0.59 | 0.31 | 1.9x | faster (-92 %) |
| `lowres-por.png` | 1 | 1.17 | 0.80 | 0.34 | 2.3x | faster (-71 %) |
| `noisy-eng.jpg` | 1 | 2.73 | 0.88 | 0.38 | 2.3x | faster (-86 %) |
| `multicolumn-eng.png` | 1 | 2.08 | 0.99 | 0.44 | 2.3x | faster (-79 %) |
| `native-text.pdf` | 1 | 0.58 | 0.02 | 0.02 | 1.1x | faster (-97 %) |
| `multiframe.tiff` | 3 | 4.23 | 3.01 | 0.91 | 3.3x | faster (-78 %) |

The service now beats the legacy parser on **every** document, by 62-65% on A4 scans and
single pages, 71-92% on the small quality documents and 95-97% on born-digital PDFs. The
multi-page scans that were 40-59% *slower* than legacy are 62-63% faster. The break-even
page count of the 1.0.0 analysis is gone.

| path | runs ok | pages/s (all docs) | pages/s (A4 tier) | CPU-s per page | peak memory |
| --- | --- | --- | --- | --- | --- |
| legacy (unchanged) | 61/61 | 0.44 | 0.40 | 3.24 | 467 MiB |
| service 1.0.0 | 61/61 | 0.44 | 0.31 | 4.00 | 499 MiB |
| service 1.1.0 | 61/61 | 1.46 | 1.11 | 1.03 | 712 MiB |
| acl 1.0.0 | 58/61 | 0.39 | 0.25 | 3.81 | 787 MiB |
| acl 1.1.0 | 61/61 | 1.45 | 1.10 | 1.03 | 861 MiB |

Through the ACL, which failed the 8-page scan in 1.0.0, all 61 runs now succeed. The 30 s
timeout leaves room for about 20-25 scanned pages at 2 CPUs (1.2-1.5 s a page here) instead of 5.
CPU per page falls by a factor of 3.9 (4.00 to 1.03 CPU-s), most of it from running Tesseract
once and from no longer spinning 16 threads per process.

### Throughput (E2, 4 CPUs, 16-page batch)

| workers | 1.0.0 pages/s (OMP unset) | 1.0.0 pages/s (OMP=1) | 1.1.0 pages/s | best-to-best | 1.0.0 CPU-s/page (unset) | 1.1.0 CPU-s/page | 1.1.0 p50 s | 1.1.0 p95 s | 1.1.0 peak memory |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 0.26 | 0.22 | 0.64 | 2.5x | 9.0 | 2.4 | 2.4 | 5.3 | 712 MiB |
| 2 | 0.36 | 0.36 | 1.04 | 2.9x | 9.2 | 2.4 | 2.5 | 5.7 | 817 MiB |
| 4 | 0.29 | 0.50 | 1.14 | 2.3x | 9.3 | 2.5 | 4.3 | 7.4 | 993 MiB |

Against the best legacy configuration (0.24 pages/s) the service delivers **4.8x** with 4
workers, up from 2.1x. Two things changed the scaling: each worker is now faster, and a
single document keeps several CPUs busy, so one worker already reaches 0.64 pages/s (2.5x the
1.0.0 best for one worker). The latency under load of a document is 2.4-4.3 s at the median
(was 3.9-8.7 s).

### Settings (E3, 2 CPUs, 2 workers)

| variant | A4 PNG p50 s | 1-page scan p50 s | 5-page scan p50 s | quality tier F1 | quality tier conf | A4 docs F1 (worst) |
| --- | --- | --- | --- | --- | --- | --- |
| default | 2.3 | 2.3 | 7.6 | 81.0 | 90.9 | 100.0 |
| deskew | 2.6 | 2.6 | 8.4 | 93.5 | 91.5 | 100.0 |
| dpi150 | 2.3 | 1.9 | 6.3 | 81.0 | 90.9 | 100.0 |
| dpi300 | 2.3 | 3.2 | 10.7 | 81.0 | 90.9 | 100.0 |
| noarchive | 2.2 | 2.2 | 7.3 | 80.9 | 90.6 | 100.0 |
| omp16 | 2.9 | 2.8 | 13.6 | 81.0 | 90.9 | 100.0 |
| parallel1 | 2.3 | 2.3 | 12.1 | 81.0 | 90.9 | 100.0 |
| recommended | 4.8 | 4.4 | 14.7 | 99.9 | 95.4 | 100.0 |


What each variant says about the changes:

* **`parallel1`** (pages one after the other, everything else new) reads the 5-page scan in
  12.1 s against 7.6 s: parallel pages are worth **37%** on a multi-page document and nothing
  on a single page (2.3 s both ways). With `OCR_PAGE_PARALLELISM` automatic and 2 CPUs the
  second CPU, idle in a sequential run, is used.
* **`noarchive`** is 2.2 s, 2.2 s and 7.3 s: the searchable PDF now costs 3-4% of the time
  where it used to double it (1.0.0: 2.7 against 5.4 s).
* **`omp16`** (Tesseract's old default of one thread per host core, everything else new) is
  2.9, 2.8 and 13.6 s: `OMP_THREAD_LIMIT=1` is still worth 21-44% on top of the other changes,
  and is the reason the image sets it.
* **DPI** keeps its trade: 150 dpi is 17% faster and 300 dpi 40% slower on the 5-page scan,
  with the same word F1 (100.0) on the A4 documents.
* **Deskew** costs 0.3 s on an A4 page (10-13%) and raises the quality tier's F1 from 81.0 to 93.5
  as before.
* **The recommended profile now costs about 2x** the default (4.8, 4.4 and 14.7 s against 2.3,
  2.3 and 7.6). In 1.0.0 it was +5-7%. The reason is the other side of the speed-up: the
  default path got twice as fast, but denoise makes the text come from a cleaned copy and the
  PDF from the picture, which are two different images and so two runs, and the 0.5 s of deskew
  and 0.2 s of denoise per page are now a larger share. It still gives F1 99.9 against 81.0
  and 95.4 mean confidence against 90.9, so it can be worth the price for damaged scans; at
  4.8 s an A4 page it is still faster than the legacy parser's 6.4 s. Building the PDF from the
  cleaned image's word boxes laid over the original would remove the second run: not done.

### What changed in the answers to the questions of the issue

* **When is the remote service slower?** In 1.1.0 not on this corpus, at 2 CPUs. It was
  slower only on multi-page scans (the two runs per page and the sequential pages), and that
  is fixed. A document is still bound by the ACL timeout (30 s per attempt) and by the service's
  CPU; a service with fewer CPUs than the 2 measured here, or heavy preprocessing, moves that
  limit, so measure it on the deployed size.
* **Do 2 workers, DPI and preprocessing matter?** Workers still set concurrency and now scale
  from a higher base (0.64, 1.04 and 1.14 pages/s with 1, 2 and 4 workers on 4 CPUs): the third
  and fourth workers add little (+10%) because a single document already uses several CPUs.
  Match `OCR_SERVICE_WORKERS` x `OCR_PAGE_PARALLELISM` to the container's CPUs, not above. DPI
  and preprocessing behave as in 1.0.0; only the *relative* cost of preprocessing grew.
* **Quality** is unchanged: word F1 is the same on every document, and `mean_confidence`
  is 93.0 against 92.8. The one visible difference is on the noisy 300 dpi JPEG, where the
  resolution hint now reaching the recognition gives 31.3% word similarity (1.0.0: 31.0%).

### The costs of 1.1.0

* **Memory rose by about 40%:** the service container peaked at 712 MiB at 2 workers in E1
  (499 MiB in 1.0.0), and in E2 at 712, 817 and 993 MiB with 1, 2 and 4 workers: about 100 MiB
  more per worker than before, because several pages of a document are now recognised at the
  same time (each with its image and its Tesseract process). Set the container's memory limit
  from these figures, not from 1.0.0's.
* **A worker uses several CPUs for one document.** Under load, two documents at once on 2 CPUs
  share them; throughput is as measured (E2 ran with the defaults) but a single document's
  latency under load is higher than on an idle service. `OCR_PAGE_PARALLELISM=1` gives the
  1.0.0 behaviour of one CPU per document.
* **The text of an archived request can differ slightly from a text-only request** on damaged
  scans (the resolution hint reaches only runs that build a PDF); on the whole corpus the two
  are identical except for the JPEG above.

### Update: the OCR now runs off the event loop

Both versions above ran the engine inside the route, on the worker's event loop, so a busy worker
could answer nothing else, health checks included (found by the load test in
[e2e-and-load.md](e2e-and-load.md)). It now runs in a thread with one document per worker
(`OCR_WORKER_CONCURRENCY`, default 1), which keeps the CPU model of these measurements.
Re-measured with this document's throughput phase (4 CPUs, pages/s with 1, 2 and 4 workers):
0.64, 1.04 and 1.14 above; 0.62, 1.02 and 1.29 after, all inside the run-to-run noise. Where the
text above says a worker "serves one document at a time", that is still true by default; it is
now a limit and no longer a side effect of a blocked loop.

# The 1.0.0 baseline

Everything below this line, up to the limits, is the first run, kept as the record of what
motivated the changes above. Its numbers are for service 1.0.0.

## What it says (1.0.0)

1. **For a single page the service is faster; for a multi-page scan the legacy parser is.**
   An A4 page takes 5.3-5.9 s on the service and 6.4-6.8 s on the legacy parser (13-20%
   less), a small image 1.0 s against 2.1 s. A 5-page scan takes **27.8 s against 19.8 s**
   and an 8-page one **41.2 s against 26.0 s** (+40% and +59%).
2. **Why: the service reads every page twice and one page at a time.** With an archive
   requested (the monolith always asks) the engine runs Tesseract once for the text and
   again to build the searchable PDF; the `noarchive` variant measures exactly half the
   time (A4 page 2.7 s against 5.4 s). The legacy parser (OCRmyPDF) spreads the pages of a
   document over its worker threads; the service gives one document to one worker.
3. **The ACL's 30 s timeout is the practical limit.** The 5-page scan answers in 27.5 s,
   2.5 s under it; the 8-page scan (41 s) failed **3 of 3** runs through the ACL. With the
   monolith's defaults (3 attempts, then fallback) that document would cost about
   3 x 30 s + the 26 s legacy run, roughly **2 minutes instead of 26 seconds**, and the
   service finishes every attempt the client abandoned: its CPU during the ACL run (567
   CPU-s) is within 5% of the run without timeouts (597).
4. **Born-digital PDFs are an order of magnitude faster remotely** (0.02-0.05 s against
   0.6-0.9 s): neither path runs OCR, but the legacy one still rebuilds a PDF/A.
5. **The HTTP hop costs nothing measurable.** The ACL (a real `AclDocumentParser` call) and a
   bare HTTP client are within 0.3 s on every document and never more than 0.06 s apart in the
   ACL's disfavour. On the monolith's side the ACL used **1.2 CPU-seconds and 163 MiB for the
   whole A4 run**, against the 3.2 CPU-seconds *per page* of the legacy parser.
6. **Workers are the service's concurrency, and Tesseract's threads fight them.** A worker
   handles one document at a time. On a 4-CPU budget throughput went 0.22 -> 0.36 -> 0.50
   pages/s with 1, 2 and 4 workers (the legacy parser: 0.23, 0.24, 0.17 with 1, 2 and 4
   processes). That holds only with `OMP_THREAD_LIMIT=1`: left unset, 4 workers dropped to
   0.29 pages/s and used twice the CPU.
7. **`OMP_THREAD_LIMIT` is the best free win in the data.** With 2 CPUs and 2 workers,
   `OMP_THREAD_LIMIT=2` makes every document about 25% faster (A4 page 4.0 s against 5.4 s)
   at no quality cost.
8. **Quality is a draw out of the box, and better with the service's flags.** Word F1 on the
   quality tier: legacy 82.5, service 80.9 (default), 93.4 (deskew) and 99.9 (the
   recommended profile). Both read a 9 degree skew as empty text, the legacy parser wins on
   noise (68 against 59), and out of the box the service beats it on no quality document. Only
   the service reports a `mean_confidence`.

## Method

### The three paths

All three run on the same machine, in Docker, each in a container with the same CPU budget
(`--cpus`), and the clients run in the monolith's own image so the client stack is the same.

| Path | What it is |
| --- | --- |
| **legacy** | Paperless-ngx 3.2.1's `RasterisedDocumentParser` called in-process: OCRmyPDF, Tesseract, unpaper (`OCR_CLEAN=clean`), deskew and page rotation on (the Paperless defaults), PDF/A output via Ghostscript. Paperless' own settings are untouched. |
| **acl** | The monolith's remote path: the `AclDocumentParser` of `capstone-paperless-ngx` calling the service over HTTP with the compose values (30 s timeout, 3 s connect timeout), **fallback disabled** so a failure counts as a failure and not as a legacy run, and **one attempt** instead of three so that a timeout is measured once instead of tripled. |
| **service** | A plain `httpx` client on `POST /api/v1/ocr/process`: the same request without the ACL. |

The comparison is parser to parser: it leaves out what the monolith does around the parser
(the upload, the Celery task, the database, the thumbnail and the index), which is the same
whichever path ran. `benchmark-baseline.sh` of the monolith measures that whole pipeline; this
isolates the OCR. Language is `por+eng` everywhere, an archive is always requested (the
monolith sets `PAPERLESS_ARCHIVE_FILE_GENERATION=always`), and the service's rate limit is off.

### The corpus

15 documents, 37 pages, all synthetic with exact ground truth (`scripts/bench_corpus.py`):

* the 8 **quality** documents of `tests/fixtures/ocr` (see [ocr-quality.md](ocr-quality.md)):
  clean English and Portuguese, a 9 degree skew, a 75 dpi scan, a noisy JPEG, two columns,
  a native-text PDF and a 3-frame TIFF;
* 7 **A4** documents at 300 dpi, the size that decides latency: two 45-line images, scanned
  PDFs of 1, 5 and 8 pages, and born-digital PDFs of 1 and 10 pages.

### The experiments

| | Question | Setup |
| --- | --- | --- |
| **E1** | Latency, quality, resources | 2 CPUs per container, 2 service workers, one document at a time. One warm-up run (reported apart in the raw data), then 5 timed runs per quality document and 3 per A4 document. |
| **E2** | Throughput and workers | 4 CPUs. A batch of 16 pages (two A4 images, a 1-page and a 5-page scan, twice) through N concurrent clients: service workers 1/2/4 with and without `OMP_THREAD_LIMIT=1`, against 1/2/4 concurrent legacy processes (the monolith's Celery workers) sharing the same 4 CPUs. |
| **E3** | Settings | The service alone, 2 CPUs, 2 workers, 3 runs: `OMP_THREAD_LIMIT` 1 and 2, PDF render DPI 150 and 300, deskew, the recommended preprocessing profile, and no archive. |

### What the columns mean

* **p50 / p95**: of the successful runs of a document. With 3 to 5 runs p95 is in practice
  the slowest run: it shows how much a path varies, not a tail.
* **F1**: word-level F1 against the known text (order ignored), averaged over the runs; the
  quality tables add an order-sensitive similarity. **mean_confidence**: what Tesseract
  reports; only the service exposes it (OCRmyPDF does not).
* **pages/s**: pages of successful runs over the time of *all* runs, so a run that times
  out counts its time and no pages.
* **CPU-s per page**: CPU seconds of the container that did the OCR (read from its cgroup)
  over the pages it was asked for, warm-up and cold runs included. For `legacy` that
  container is the parser's own and also contains Django's start-up and the database
  migration, a constant of roughly 10-15 CPU-seconds that weighs on short runs.
* **peak memory**: the cgroup's `memory.peak`.

## Environment

| | |
| --- | --- |
| Date | 2026-11-24 (the legacy throughput rows and the `noarchive` variant were re-run the same day with the same images) |
| Host | AMD Ryzen 7 5700G with Radeon Graphics, 16 threads, 19.4 GiB |
| OS / Docker | Linux 7.3.4-300.fc45.x86_64, Docker 29.10.0 |
| CPU budget | 2 CPUs per container (E1, E3), 4 (E2); the host was otherwise idle |
| Service image | `paperless-ocr-service:local`, id `1810cee99c72`, built 2026-11-24T11:46:33; tesseract 5.3.0, Python 3.12.16, languages eng osd por; repo commit `c81cf52` |
| Paperless image | `paperless-ocr-acl-modernized:3.2.1`, id `eeb308b2f8a8`, built 2026-11-23T08:28:50; tesseract 5.5.0, OCRmyPDF 17.12.1, Ghostscript 10.05.1, unpaper 7.0.0, Python 3.14.7; capstone commit `9b8a1cc` |
| Language | `por+eng` |

**The two images do not carry the same Tesseract** (5.3.0 in the service, 5.5.0 in Paperless),
a difference this benchmark cannot separate from the rest. Legacy settings that differ from
the service's defaults: unpaper cleaning, deskew and rotation detection are on in
Paperless and off in the service.

## Results

### E1: latency, quality and resources

### Per document (sequential, warm)

| document | pages | legacy p50 s | legacy p95 s | legacy ok | legacy F1 | acl p50 s | acl p95 s | acl ok | acl F1 | service p50 s | service p95 s | service ok | service F1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `a4-eng.png` | 1 | 6.43 | 6.60 | 3/3 | 100.0 | 5.45 | 5.50 | 3/3 | 100.0 | 5.57 | 5.62 | 3/3 | 100.0 |
| `a4-por.png` | 1 | 6.78 | 6.78 | 3/3 | 100.0 | 5.79 | 5.81 | 3/3 | 100.0 | 5.91 | 5.97 | 3/3 | 100.0 |
| `a4-eng-scan-1p.pdf` | 1 | 6.58 | 6.61 | 3/3 | 100.0 | 5.18 | 5.22 | 3/3 | 100.0 | 5.26 | 5.32 | 3/3 | 100.0 |
| `a4-por-scan-5p.pdf` | 5 | 19.80 | 19.95 | 3/3 | 100.0 | 27.54 | 27.61 | 3/3 | 100.0 | 27.84 | 27.86 | 3/3 | 100.0 |
| `a4-eng-scan-8p.pdf` | 8 | 25.99 | 26.01 | 3/3 | 100.0 | fail | fail | 0/3 | n/a | 41.24 | 41.94 | 3/3 | 100.0 |
| `a4-eng-native-1p.pdf` | 1 | 0.58 | 0.58 | 3/3 | 100.0 | 0.08 | 0.09 | 3/3 | 100.0 | 0.02 | 0.02 | 3/3 | 100.0 |
| `a4-por-native-10p.pdf` | 10 | 0.90 | 0.90 | 3/3 | 100.0 | 0.12 | 0.15 | 3/3 | 100.0 | 0.05 | 0.05 | 3/3 | 100.0 |
| `clean-eng.png` | 1 | 2.13 | 2.17 | 5/5 | 100.0 | 0.99 | 1.01 | 5/5 | 100.0 | 1.00 | 1.07 | 5/5 | 100.0 |
| `clean-por.png` | 1 | 2.19 | 2.21 | 5/5 | 100.0 | 0.96 | 0.99 | 5/5 | 100.0 | 1.00 | 1.12 | 5/5 | 100.0 |
| `skewed-eng.png` | 1 | 3.79 | 3.90 | 5/5 | 0.0 | 0.57 | 0.58 | 5/5 | 0.0 | 0.59 | 0.59 | 5/5 | 0.0 |
| `lowres-por.png` | 1 | 1.17 | 1.19 | 5/5 | 91.7 | 0.80 | 0.81 | 5/5 | 90.9 | 0.80 | 0.81 | 5/5 | 90.9 |
| `noisy-eng.jpg` | 1 | 2.73 | 2.75 | 5/5 | 68.2 | 0.88 | 0.89 | 5/5 | 58.8 | 0.88 | 0.89 | 5/5 | 58.8 |
| `multicolumn-eng.png` | 1 | 2.08 | 2.10 | 5/5 | 100.0 | 0.98 | 0.99 | 5/5 | 97.7 | 0.99 | 1.01 | 5/5 | 97.7 |
| `native-text.pdf` | 1 | 0.58 | 0.60 | 5/5 | 100.0 | 0.03 | 0.03 | 5/5 | 100.0 | 0.02 | 0.02 | 5/5 | 100.0 |
| `multiframe.tiff` | 3 | 4.23 | 4.29 | 5/5 | 100.0 | 2.90 | 2.97 | 5/5 | 100.0 | 3.01 | 3.26 | 5/5 | 100.0 |

### Summary

| path | runs ok | success | pages/s (all docs) | pages/s (A4 tier) | word F1 | mean_confidence | CPU-s per page | peak memory |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| legacy | 61/61 | 100 % | 0.44 | 0.40 | 88.5 | n/a (not exposed) | 3.24 | 467 MiB |
| acl | 58/61 | 95 % | 0.39 | 0.25 | 86.8 | 92.7 | 3.81 | 787 MiB |
| service | 61/61 | 100 % | 0.44 | 0.31 | 87.5 | 92.8 | 4.00 | 499 MiB |

Quality tier, by document (word F1 and order similarity, in percent):

| document | legacy F1 | legacy order | service F1 | service order | service conf |
| --- | --- | --- | --- | --- | --- |
| `clean-eng.png` | 100.0 | 100.0 | 100.0 | 100.0 | 95.1 |
| `clean-por.png` | 100.0 | 100.0 | 100.0 | 100.0 | 95.8 |
| `lowres-por.png` | 91.7 | 91.7 | 90.9 | 90.9 | 79.0 |
| `multicolumn-eng.png` | 100.0 | 63.6 | 97.7 | 63.6 | 94.6 |
| `multiframe.tiff` | 100.0 | 100.0 | 100.0 | 100.0 | 95.1 |
| `native-text.pdf` | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| `noisy-eng.jpg` | 68.2 | 54.5 | 58.8 | 44.7 | 74.3 |
| `skewed-eng.png` | 0.0 | 0.0 | 0.0 | 0.0 | n/a |

### E2: throughput and workers

| config | concurrent | pages | wall s | pages/s | latency p50 s | latency p95 s | failed | CPU-s per page | peak memory |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| legacy-p1 | 1 | 16 | 69.7 | 0.23 | 6.9 | 14.4 | 0 | 7.12 | 623 MiB |
| legacy-p2 | 2 | 16 | 67.6 | 0.24 | 10.0 | 20.1 | 0 | 7.17 | 720 MiB |
| legacy-p4 | 4 | 16 | 92.7 | 0.17 | 13.3 | 32.9 | 0 | 7.80 | 1120 MiB |
| service-w1-omp1 | 1 | 16 | 73.6 | 0.22 | 4.7 | 22.9 | 0 | 4.53 | 295 MiB |
| service-w1-ompunset | 1 | 16 | 62.6 | 0.26 | 3.9 | 19.8 | 0 | 9.03 | 354 MiB |
| service-w2-omp1 | 2 | 16 | 44.7 | 0.36 | 4.5 | 22.8 | 0 | 4.53 | 578 MiB |
| service-w2-ompunset | 2 | 16 | 44.1 | 0.36 | 5.1 | 22.6 | 0 | 9.19 | 587 MiB |
| service-w4-omp1 | 4 | 16 | 32.2 | 0.50 | 8.7 | 22.9 | 0 | 4.53 | 842 MiB |
| service-w4-ompunset | 4 | 16 | 55.2 | 0.29 | 7.9 | 38.2 | 0 | 9.34 | 648 MiB |

`legacy-pN` is N concurrent parser processes (each with 4/N OCRmyPDF threads); `service-wN`
is N workers with N concurrent clients, `omp1` meaning `OMP_THREAD_LIMIT=1` and `ompunset`
leaving Tesseract's OpenMP threads at their default (as many as the host has cores: 16).

### E3: settings on the service

| variant | A4 PNG p50 s | 1-page scan p50 s | 5-page scan p50 s | quality tier F1 | quality tier conf | A4 docs F1 (worst) |
| --- | --- | --- | --- | --- | --- | --- |
| default | 5.4 | 5.1 | 27.0 | 80.9 | 90.6 | 100.0 |
| deskew | 5.6 | 5.4 | 28.4 | 93.4 | 91.2 | 100.0 |
| dpi150 | 5.4 | 4.4 | 23.2 | 80.9 | 90.6 | 100.0 |
| dpi300 | 5.4 | 6.5 | 34.0 | 80.9 | 90.6 | 100.0 |
| noarchive | 2.7 | 2.7 | 14.1 | 80.9 | 90.6 | 100.0 |
| omp1 | 4.4 | 4.3 | 22.8 | 80.9 | 90.6 | 100.0 |
| omp2 | 4.0 | 4.0 | 21.1 | 80.9 | 90.6 | 100.0 |
| recommended | 5.8 | 5.4 | 28.4 | 99.9 | 95.4 | 100.0 |

## Analysis

### When the remote service is faster, and when it is not

**Faster** where the legacy parser pays fixed costs that do not depend on the page. Its
pipeline (PDF/A through Ghostscript, unpaper, rotation detection, an image-to-PDF
conversion) costs about a second even for a tiny page, so small images and single pages come
back in half the time or less (1.0 s against 2.1 s; 5.3 s against 6.6 s for a 1-page scan).
Born-digital PDFs show it most: the service hands back the PDF it was given in 20-50 ms, the
legacy parser spends 0.6-0.9 s producing a PDF/A it will then store.

**Slower** on documents with many pages, by up to 59% at 8 pages. The mechanism is the two
passes and the single thread of work per document (findings 1 and 2): `noarchive` brings the
5-page scan from 27.0 s to 14.1 s, below the legacy 19.8 s, but the monolith asks for the
archive. Both parts of the fix are in the service's engine: build the searchable PDF from
the same Tesseract run that produced the text (`pytesseract` can return the PDF and the
TSV from one call), and OCR the pages of one document in parallel when there are CPUs to
spare. Neither is done here; this benchmark is what would measure them.

**The break-even** on this hardware at 2 CPUs is around 2 pages of scan (a straight line
through the 1-page and 5-page results crosses at 1.6): below it the service wins, above it the
legacy parser does. What matters more in production is the
**timeout**: the ACL gives each attempt 30 s, the service needs about 5.3 s per scanned page
at 2 CPUs, so documents above roughly 5 pages are at risk, and a failed attempt is not free
(the service finishes the work the client gave up on, so a timed-out attempt still spends the
capacity; the third failing run of the 8-page scan took 38.8 s, not 30 s).
Either raise `OCR_ACL_TIMEOUT_SECONDS` (60 s covers about 10 pages at these speeds), cap the
pages the monolith sends remotely, or give the service more CPUs.

**The network is not the cost.** The ACL and the bare client are within 0.3 s on every
document, 5 MB uploads included, on the same host; the largest gap is the 5-page scan (27.5 s
through the ACL, 27.8 s direct). On the born-digital PDFs, where nothing else is going on,
the ACL is 0.05-0.06 s slower: that is its own work (hashing the input, decoding and
writing the archive). A real network adds its own latency;
a Compose `backend` network adds none that shows here.

### Workers (E2)

The service's route runs the engine inside the event loop, so a worker serves **one document
at a time** and the worker count is the concurrency. With `OMP_THREAD_LIMIT=1` the 16-page
batch took 73.6 s, 44.7 s and 32.2 s with 1, 2 and 4 workers: 1.6x and 2.3x the single
worker, not 2x and 4x because the batch ends with a 5-page document that one worker must
finish alone (22.9 s), a tail no worker count shortens. The legacy parser does not scale
this way: its one process already uses all the threads it is given, so 2 processes gave the
same throughput (0.24 pages/s) and 4 gave less (0.17: the memory peak reached 1.1 GiB and
the processes fought for the cores). At 4 CPUs the service with 4 workers delivered **2.1x**
the pages per second of the best legacy configuration.

The default of **2 workers** is therefore a throughput choice, not a quality one: workers
change neither the text nor the latency of a single document (E1 ran with 2), they change how
many documents are in flight, at about 200 MiB of memory per worker (295 MiB with 1 worker,
842 MiB with 4). `OCR_SERVICE_WORKERS` (new) sets it. The per-worker rate limit budgets scale
with it.

**Tesseract's own threads are the trap.** Tesseract starts as many OpenMP threads as the host
has cores (16 here) however small the container's CPU quota. They spin when idle: with
`OMP_THREAD_LIMIT` unset one worker burned 9.0 CPU-seconds per page, with it set to 1 it
burned 4.5 for the same pages, and with 4 workers on 4 CPUs the oversubscription cut
throughput from 0.50 to 0.29 pages/s and pushed p95 from 22.9 s to 38.2 s. In E3 the same
effect appears per document: unbounded 5.4 s, `OMP_THREAD_LIMIT=1` 4.4 s, `=2` (the CPU
quota) 4.0 s. The rule the data supports is **workers x OMP threads <= CPUs**.

### DPI (E3)

The render DPI only touches scanned PDFs. 150 dpi made the 5-page scan 14% faster
(23.2 s against 27.0 s) and 300 dpi 26% slower (34.0 s); the 1-page scan moved by -14% and
+27%. **Word F1 on the A4 documents did not change at any of them** (100.0), because the
corpus text is clean 10 pt type. That is the limit of the evidence: small print, faint
ink or a poor scan lose characters at low DPI and gain at high DPI, which this corpus
cannot show. 200 (the default) is a safe middle; 150 is worth trying where documents are
large-type forms and the timeout is tight.

### Preprocessing (E3)

Against the default, **deskew** costs 0.2-1.4 s (5.6 s against 5.4 s for an A4 page, 28.4 s
against 27.0 s for 5 pages, about +5%) and lifts the quality tier's F1 from 80.9 to 93.4: it
turns the 9 degree page from empty to perfect. The **recommended profile** (300 dpi target,
deskew, denoise, layout) costs 5-7% on the same documents and gives F1 99.9 and a mean
confidence of 95.4 against 90.6. That is much cheaper than the 47% the [ADR 0005
estimate](adr/0005-ocr-preprocessing-defaults.md) gave for English-only OCR without an
archive: here Tesseract runs twice per page over two languages, so the same preprocessing is
a smaller share of the work. The fixed cost of the steps is the same (about 0.5 s of deskew and
0.2 s of denoise per A4 page); the relative cost depends on how much else a page costs.
These flags change the service's answers, not the legacy parser's: against the legacy
parser the recommended profile reads the quality tier 17 points better (99.9 against 82.5).

### Quality, honestly

On clean pages, multi-frame TIFFs and born-digital PDFs the two paths read the same words.
The differences are all on the damaged documents. The legacy parser's unpaper cleaning helps
on the noisy JPEG (F1 68 against 59, order 55 against 45) and it reads the two-column page
slightly better by word (100 against 97.7), though both interleave the columns (order 63.6).
Neither recovers the 9 degree skew: OCRmyPDF deskews it (its log says so) but still returns no
text. The service does with `OCR_PREPROCESS_DESKEW`. Without flags the service is not a
quality upgrade; with them it is.

### Resources

At 2 CPUs the legacy parser used **3.2 CPU-seconds per page** and the service **4.0** (3.8
for the ACL run), peak memory 467 MiB for the parser's container and 499 MiB for the service
container (2 workers). The service burns about a fifth more CPU for the same pages (the second
Tesseract pass), but **the CPU and the memory move out of the monolith**: the ACL's own process
used 1.2 CPU-seconds and peaked at 163 MiB (Python and Django included) over the whole A4 run,
where the legacy parser took about 470 MiB (up to 1.1 GiB with 4 processes) and 3.2 CPU-seconds
for every page. That is the reason to have a remote service at all, and the service can be
sized and scaled alone. The cost is that the OCR now competes for the service's CPU, not the
monolith's: size it from E2.

## Recommendations

1. Set **`OMP_THREAD_LIMIT`** in the service container so that workers x threads does not
   exceed its CPUs (`1` with 2 or more workers is the safe default). Free, 20-25% faster.
2. Keep **`OCR_SERVICE_WORKERS`** equal to the CPUs you give the container (2 workers on 2
   CPUs); more only adds memory and tail latency.
3. Raise **`OCR_ACL_TIMEOUT_SECONDS`** to 60 s or more, or cap the page count sent to the
   service, before routing multi-page scans to it. The default 30 s fails above about 5 pages.
4. Build the **archive from the same Tesseract pass** and **OCR pages in parallel**:
   together they should remove most of the 40-60% gap on multi-page scans; re-run this
   benchmark to measure it.
5. Try **deskew** (and the recommended profile) on real documents: it is the one setting
   that changes what is found, at about +5% latency.

## Limits of this benchmark

* **One machine, one run per configuration**, three to five repetitions each. Differences
  under about 10% (and any p95) are inside the noise.
* **Synthetic documents.** The text is exact and clean; real scans are worse and slower, and
  confidence and F1 would be lower for both paths. Latency per page is representative of A4
  at 300 dpi with dense text; sparse pages are faster.
* **Two Tesseract versions** (5.3.0 and 5.5.0) and two sets of surrounding tools: this is a
  comparison of the two *stacks* as they are deployed, not of one change.
* **Parser level.** The monolith's own overhead is outside it (see Method).
* **A shared host.** Containers share the kernel, the memory bus and turbo clocks; the host
  was idle but the CPU quota (`--cpus`) limits time, not cache or frequency.
* **CPU-s per page** for `legacy` includes the start-up of Django (about 10-15 CPU-s), which
  inflates short runs; the E2 rows divide by the measured and the warm-up pages.
* **One attempt** in the ACL runs; the real configuration retries three times.

## Reproducing

```bash
make test-image                       # the service and test images
# the Paperless image comes from the monolith: make modernized-up in capstone-paperless-ngx
scripts/benchmark-ab.sh all           # about 70 minutes; or: latency | throughput | settings
python3 scripts/bench_report.py report benchmark-out/<run>   # the tables above
```

`BENCH_CPUS`, `BENCH_CPUS_SCALE`, `BENCH_REPEAT_QUALITY`, `BENCH_REPEAT_A4`, `BENCH_VARIANTS`
and `BENCH_E2` are documented at the top of the script. The corpus is generated on the fly
(`scripts/bench_corpus.py`) and is deterministic given the font.
