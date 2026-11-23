"""Scores the OCR quality corpus under different preprocessing settings.

    PYTHONPATH=src python scripts/benchmark_ocr.py [--json out.json] [--repeat 3]

Needs Tesseract (with por and eng) and Poppler, so run it in the Docker image:

    docker run --rm -v "$PWD:/work:ro" -e PYTHONPATH=/work/src \\
        paperless-ocr-service-test:local python /work/scripts/benchmark_ocr.py

For every fixture of ``tests/fixtures/ocr`` and every configuration it prints:

* ``conf``  the mean Tesseract confidence the service reports (``mean_confidence``);
* ``sim``   how close the text is to the known ground truth, in percent (words,
            lowercased, in order: it also drops when the reading order is wrong);
* ``lines`` how many lines the text has;
* ``s``     wall-clock seconds for the document (best of ``--repeat``).

Confidence is Tesseract's opinion of itself and can rise while the text gets worse,
so ``sim`` is the number to trust; both are shown because the issue asks for the
confidence.
"""

from __future__ import annotations

import argparse
import difflib
import io
import json
import re
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "ocr"

from ocr_service.engine import OcrEngine  # noqa: E402
from ocr_service.preprocess import QualityConfig  # noqa: E402

CONFIGS: dict[str, QualityConfig] = {
    "default": QualityConfig(),
    "dpi300": QualityConfig(target_dpi=300),
    "binarize": QualityConfig(binarize=True),
    "denoise+binarize": QualityConfig(denoise=True, binarize=True),
    "deskew": QualityConfig(deskew=True),
    "denoise": QualityConfig(denoise=True),
    "layout": QualityConfig(preserve_layout=True),
    "recommended": QualityConfig(target_dpi=300, deskew=True, denoise=True, preserve_layout=True),
    "everything": QualityConfig(
        target_dpi=300, deskew=True, denoise=True, binarize=True, preserve_layout=True
    ),
}
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".tiff": "image/tiff", ".pdf": "application/pdf"}


def words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower())


def similarity(expected: str, got: str) -> float:
    matcher = difflib.SequenceMatcher(None, words(expected), words(got), autojunk=False)
    return round(100 * matcher.ratio(), 1)


def run(path: Path, quality: QualityConfig, language: str, repeat: int) -> dict[str, Any]:
    engine = OcrEngine(quality=quality)
    content = path.read_bytes()
    best = float("inf")
    for _ in range(repeat):
        started = time.perf_counter()
        result = engine.process(
            content=content,
            mime_type=MIME[path.suffix],
            language=language,
            produce_archive=False,
        )
        best = min(best, time.perf_counter() - started)
    return {
        "text": result.text,
        "conf": result.metadata.mean_confidence,
        "pages": result.page_count,
        "lines": len([line for line in result.text.splitlines() if line.strip()]),
        "seconds": round(best, 2),
    }


def first_frame_only(path: Path) -> Path:
    """What the service did with a multi-frame TIFF before every frame was read."""
    out = Path(tempfile.mkdtemp()) / "first-frame.png"
    with Image.open(path) as image:
        image.seek(0)
        buffer = io.BytesIO()
        image.save(buffer, "PNG", dpi=image.info.get("dpi", (300, 300)))
    out.write_bytes(buffer.getvalue())
    return out


def row(m: dict[str, Any]) -> str:
    return (
        f"| {m['fixture']} | {m['config']} | {m['pages']} | {m['conf']} | {m['sim']} | "
        f"{m['lines']} | {m['seconds']} |"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", type=Path)
    parser.add_argument("--repeat", type=int, default=2)
    parser.add_argument("--only", nargs="*", help="fixture names to run")
    args = parser.parse_args()

    expected = json.loads((FIXTURES / "expected.json").read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    print("| fixture | config | pages | conf | sim % | lines | s |")
    print("| --- | --- | ---: | ---: | ---: | ---: | ---: |")
    for name, truth in expected.items():
        if args.only and name not in args.only:
            continue
        configs = CONFIGS if not name.endswith(".pdf") else {"default": CONFIGS["default"]}
        for label, quality in configs.items():
            measured = run(FIXTURES / name, quality, truth["language"], args.repeat)
            measured.update(
                fixture=name, config=label, sim=similarity(truth["text"], measured["text"])
            )
            rows.append(measured)
            print(row(measured), flush=True)
    if not args.only or "multiframe.tiff" in args.only:
        old = first_frame_only(FIXTURES / "multiframe.tiff")
        try:
            measured = run(old, replace(CONFIGS["default"]), "por+eng", 1)
        finally:
            old.unlink(missing_ok=True)
            old.parent.rmdir()
        truth = expected["multiframe.tiff"]
        measured.update(fixture="multiframe.tiff", config="first frame only (before)")
        measured["sim"] = similarity(truth["text"], measured["text"])
        rows.append(measured)
        print(row(measured))
    if args.json:
        args.json.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
