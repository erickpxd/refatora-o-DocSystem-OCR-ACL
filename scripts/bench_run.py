"""Runs the benchmark corpus through one OCR path and writes the measurements as JSON.

Three paths, all fed the same documents with the same language and archive request:

``legacy``   the monolith's own parser: Paperless-ngx 3.2.1 ``RasterisedDocumentParser``
             (OCRmyPDF + Tesseract + Ghostscript PDF/A), called in-process.
``acl``      the monolith's remote path: the ``AclDocumentParser`` of the Anti-Corruption
             Layer calling the OCR service over HTTP, fallback disabled so a failure is a
             failure and not a silent legacy run.
``service``  a plain HTTP client against the service (what the ACL adds nothing to).

``legacy`` and ``acl`` need the Paperless image (they import Paperless and the ACL), so
this is meant to run there; ``scripts/benchmark-ab.sh`` does that. ``service`` needs only
httpx. Two modes:

* sequential (default): every document is run once as a warm-up (reported as ``cold``)
  and then ``--repeat`` times; the latency of each run is recorded;
* throughput (``--throughput a.png,b.pdf``): that batch, ``--batch-repeat`` times over,
  is pushed through ``--clients`` concurrent clients (threads), or split into
  ``--shard I/N`` for N concurrent legacy processes (the Celery workers of the monolith).

Text is scored against the manifest's ground truth (word F1, and order similarity for
short texts) and never stored. CPU and memory come from the container's cgroup.
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import json
import logging
import os
import platform
import sys
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench_lib  # noqa: E402

Runner = Callable[[Path, dict[str, Any]], dict[str, Any]]
CGROUP = Path("/sys/fs/cgroup")


# -- resources ---------------------------------------------------------------------------------


def cpu_seconds() -> float | None:
    try:
        for line in (CGROUP / "cpu.stat").read_text().splitlines():
            if line.startswith("usage_usec"):
                return int(line.split()[1]) / 1e6
    except OSError:
        pass
    return None


def memory_peak_mib() -> float | None:
    for name in ("memory.peak", "memory.max_usage_in_bytes"):
        try:
            return int((CGROUP / name).read_text().strip()) / 2**20
        except (OSError, ValueError):
            continue
    return None


# -- the three paths ---------------------------------------------------------------------------


def _django(migrate: bool) -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "paperless.settings")
    sys.path.insert(0, "/usr/src/paperless/src")
    import django

    django.setup()
    if migrate:
        from django.core.management import call_command

        call_command("migrate", verbosity=0, interactive=False)


def make_service(args: argparse.Namespace) -> Runner:
    import httpx

    client = httpx.Client(timeout=httpx.Timeout(args.timeout, connect=5.0))

    def run(path: Path, doc: dict[str, Any]) -> dict[str, Any]:
        request_id = str(uuid.uuid4())
        options = {
            "schema_version": "1.0",
            "request_id": request_id,
            "filename": path.name,
            "mime_type": doc["mime"],
            "language": args.language,
            "produce_archive": args.archive,
        }
        with path.open("rb") as handle:
            response = client.post(
                args.endpoint,
                headers={
                    "Authorization": f"Bearer {args.token}",
                    "X-Contract-Version": "1.0",
                    "X-Request-ID": request_id,
                },
                files={
                    "file": (path.name, handle, doc["mime"]),
                    "options": (None, json.dumps(options)),
                },
            )
        if response.status_code != 200:
            code = ""
            try:
                code = response.json()["error"]["code"]
            except Exception:
                pass
            return {"ok": False, "error": f"http {response.status_code} {code}".strip()}
        body = response.json()
        archive = (body.get("archive") or {}).get("content_base64", "")
        return {
            "ok": True,
            "text": body["text"],
            "pages": body.get("page_count"),
            "mean_confidence": (body.get("metadata") or {}).get("mean_confidence"),
            "archive_bytes": len(base64.b64decode(archive)) if archive else 0,
        }

    return run


def make_legacy(args: argparse.Namespace) -> Runner:
    os.environ["PAPERLESS_OCR_LANGUAGE"] = args.language
    _django(migrate=not args.skip_migrate)
    from paperless.parsers.tesseract import RasterisedDocumentParser

    def run(path: Path, doc: dict[str, Any]) -> dict[str, Any]:
        with RasterisedDocumentParser(None) as parser:
            parser.parse(path, doc["mime"], produce_archive=args.archive)
            archive = parser.get_archive_path()
            return {
                "ok": True,
                "text": parser.get_text(),
                "pages": parser.get_page_count(path, doc["mime"]),
                "mean_confidence": None,  # OCRmyPDF does not expose one
                "archive_bytes": archive.stat().st_size if archive else 0,
            }

    return run


def make_acl(args: argparse.Namespace) -> Runner:
    os.environ["PAPERLESS_OCR_LANGUAGE"] = args.language
    os.environ.update(
        {
            "OCR_ACL_ENABLED": "true",
            "OCR_ACL_ENDPOINT": args.endpoint,
            "OCR_SERVICE_TOKEN": args.token,
            "OCR_ACL_FALLBACK_ENABLED": "false",
            # the values docker-compose.modernized.yml gives the monolith
            "OCR_ACL_TIMEOUT_SECONDS": os.environ.get("OCR_ACL_TIMEOUT_SECONDS", "30"),
            "OCR_ACL_CONNECT_TIMEOUT_SECONDS": os.environ.get(
                "OCR_ACL_CONNECT_TIMEOUT_SECONDS", "3"
            ),
            "OCR_ACL_MAX_ATTEMPTS": os.environ.get("OCR_ACL_MAX_ATTEMPTS", "3"),
            "OCR_ACL_MAX_RESPONSE_BYTES": os.environ.get("OCR_ACL_MAX_RESPONSE_BYTES", "33554432"),
        }
    )
    _django(migrate=False)
    from paperless_ocr_acl.observability import EVENT_LOGGER_NAME
    from paperless_ocr_acl.parser import AclDocumentParser

    confidences: dict[str, float | None] = {}

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.getMessage() == "acl.ocr.succeeded":
                confidences[str(getattr(record, "trace_id", ""))] = getattr(
                    record, "mean_confidence", None
                )

    logging.getLogger(EVENT_LOGGER_NAME).addHandler(Capture())

    def run(path: Path, doc: dict[str, Any]) -> dict[str, Any]:
        with AclDocumentParser(None) as parser:
            parser.parse(path, doc["mime"], produce_archive=args.archive)
            if parser.ocr_source != "ocr-service":
                return {"ok": False, "error": f"answered by {parser.ocr_source}"}
            archive = parser.get_archive_path()
            return {
                "ok": True,
                "text": parser.get_text(),
                "pages": parser.get_page_count(path, doc["mime"]),
                "mean_confidence": confidences.pop(str(getattr(parser, "_trace_id", "")), None),
                "archive_bytes": archive.stat().st_size if archive else 0,
            }

    return run


MAKERS = {"service": make_service, "legacy": make_legacy, "acl": make_acl}


# -- measuring ---------------------------------------------------------------------------------


def measure(run: Runner, corpus: Path, name: str, doc: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        result = run(corpus / name, doc)
    except Exception as exc:
        result = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
    result["latency_s"] = time.perf_counter() - started
    text = result.pop("text", None)
    if result["ok"] and text is not None:
        result["words_f1"] = bench_lib.word_f1(doc["text"], text)
        result["order_sim"] = bench_lib.order_similarity(doc["text"], text)
        result["text_chars"] = len(text)
    return result


def select(manifest: dict[str, Any], spec: str) -> list[str]:
    if spec in {"all", "a4", "quality"}:
        return [n for n, d in manifest.items() if spec == "all" or d["tier"] == spec]
    names = [part.strip() for part in spec.split(",") if part.strip()]
    unknown = [n for n in names if n not in manifest]
    if unknown:
        raise SystemExit(f"not in the corpus: {', '.join(unknown)}")
    return names


def sequential(
    run: Runner, corpus: Path, manifest: dict[str, Any], names: list[str], args: Any
) -> dict:
    out: dict[str, Any] = {}
    for name in names:
        doc = manifest[name]
        cold = measure(run, corpus, name, doc)
        runs = [measure(run, corpus, name, doc) for _ in range(args.repeat)]
        out[name] = {"pages": doc["pages"], "kind": doc["kind"], "cold": cold, "runs": runs}
        ok = [r["latency_s"] for r in runs if r["ok"]]
        print(
            f"  {name:24s} {len(ok)}/{len(runs)} ok  "
            + (f"p50 {bench_lib.percentile(ok, 50):6.2f}s" if ok else cold.get("error", "failed")),
            flush=True,
        )
    return out


def throughput(
    run: Runner, corpus: Path, manifest: dict[str, Any], names: list[str], args: Any
) -> dict:
    jobs = [n for _ in range(args.batch_repeat) for n in names]
    index, count = (int(part) for part in args.shard.split("/"))
    jobs = jobs[index::count]
    for name in dict.fromkeys(jobs):  # warm the caches, unmeasured
        measure(run, corpus, name, manifest[name])
    lock = threading.Lock()
    results: list[tuple[str, dict[str, Any]]] = []
    cpu_before = cpu_seconds()
    started_epoch, started = time.time(), time.perf_counter()

    def work(name: str) -> None:
        result = measure(run, corpus, name, manifest[name])
        with lock:
            results.append((name, result))

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.clients) as pool:
        list(pool.map(work, jobs))
    wall = time.perf_counter() - started
    ok = [(n, r) for n, r in results if r["ok"]]
    pages = sum(manifest[n]["pages"] for n, _ in ok)
    latencies = [r["latency_s"] for _, r in ok]
    return {
        "clients": args.clients,
        "shard": args.shard,
        "jobs": len(jobs),
        "ok": len(ok),
        "failed": len(jobs) - len(ok),
        "errors": sorted({r["error"] for _, r in results if not r["ok"]}),
        "pages": pages,
        "wall_s": wall,
        "started_epoch": started_epoch,
        "ended_epoch": started_epoch + wall,
        "pages_per_s": pages / wall if wall else 0.0,
        "latency": bench_lib.summarize(latencies),
        "cpu_seconds": None if cpu_before is None else (cpu_seconds() or 0) - cpu_before,
    }


def environment(args: argparse.Namespace) -> dict[str, Any]:
    info: dict[str, Any] = {
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "affinity": len(os.sched_getaffinity(0)),
    }
    if args.target in {"legacy", "acl"}:
        from django.conf import settings

        info["paperless"] = {
            name: str(getattr(settings, name, None))
            for name in (
                "OCR_LANGUAGE",
                "OCR_MODE",
                "OCR_OUTPUT_TYPE",
                "OCR_CLEAN",
                "OCR_DESKEW",
                "OCR_ROTATE_PAGES",
                "OCR_IMAGE_DPI",
                "THREADS_PER_WORKER",
            )
        }
    return info


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--target", choices=sorted(MAKERS), required=True)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--docs", default="all", help="all, a4, quality or a comma list")
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--language", default="por+eng")
    parser.add_argument("--archive", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--endpoint", default="http://ocr-service:8001/api/v1/ocr/process")
    parser.add_argument("--token", default=os.environ.get("OCR_SERVICE_TOKEN", ""))
    parser.add_argument("--timeout", type=float, default=300.0, help="service client read timeout")
    parser.add_argument("--throughput", help="comma list of documents: throughput mode")
    parser.add_argument("--clients", type=int, default=1)
    parser.add_argument("--batch-repeat", type=int, default=2)
    parser.add_argument("--shard", default="0/1")
    parser.add_argument(
        "--skip-migrate", action="store_true", help="legacy: the database is already migrated"
    )
    args = parser.parse_args()

    manifest = json.loads((args.corpus / "manifest.json").read_text(encoding="utf-8"))
    run = MAKERS[args.target](args)
    print(f"[{args.label}] {args.target}", flush=True)

    cpu_before = cpu_seconds()
    started = time.time()
    payload: dict[str, Any] = {
        "label": args.label,
        "target": args.target,
        "config": {
            "language": args.language,
            "archive": args.archive,
            "repeat": args.repeat,
            "clients": args.clients,
        },
        "environment": environment(args),
    }
    if args.throughput:
        payload["throughput"] = throughput(
            run, args.corpus, manifest, select(manifest, args.throughput), args
        )
    else:
        payload["docs"] = sequential(run, args.corpus, manifest, select(manifest, args.docs), args)
    payload["started_epoch"], payload["ended_epoch"] = started, time.time()
    cpu_after = cpu_seconds()
    payload["resources"] = {
        "cpu_seconds": None if cpu_before is None or cpu_after is None else cpu_after - cpu_before,
        "memory_peak_mib": memory_peak_mib(),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    shard = args.shard.replace("/", "of")
    target = args.out if args.shard == "0/1" else args.out.with_suffix(f".shard{shard}.json")
    target.write_text(json.dumps(payload, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
