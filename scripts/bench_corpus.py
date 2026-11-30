"""Builds the benchmark corpus and its manifest.

    python scripts/bench_corpus.py OUT_DIR

The corpus is every document of ``tests/fixtures/ocr`` (small pages with one defect
each: skew, low resolution, noise, columns, a TIFF) plus A4 documents at 300 dpi, the
size that matters for latency: images, scanned PDFs of 1, 5 and 8 pages, and born-digital
PDFs. All text is synthetic and known, so every path is scored against the same truth.

``manifest.json`` lists, per document: file, MIME type, pages, kind (``image``,
``scan`` or ``native``), the exact text and the tier (``quality`` or ``a4``). Needs
Pillow, pypdf and a TrueType font with accents (the Docker test image has one).
"""

from __future__ import annotations

import io
import json
import shutil
import sys
from pathlib import Path

from PIL import Image
from pypdf import PdfReader
from pypdf import PdfWriter

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]

import make_fixtures  # noqa: E402
from documents import text_pdf  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "ocr"
A4 = (2480, 3508)  # pixels at 300 dpi
LINES_PER_PAGE = 45
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".tiff": "image/tiff", ".pdf": "application/pdf"}

# Text of the A4 pages. Each page starts a line further on, so pages differ.
SOURCES = {"eng": make_fixtures.ENG, "por": make_fixtures.POR}


def page_lines(language: str, page: int) -> list[str]:
    source = SOURCES[language]
    start = page % len(source)
    rotated = source[start:] + source[:start]
    return (rotated * LINES_PER_PAGE)[:LINES_PER_PAGE]


def a4_image(lines: list[str]) -> Image.Image:
    image = make_fixtures.page(lines, A4)
    image.info["dpi"] = (300, 300)
    return image


def scanned_pdf(language: str, pages: int) -> tuple[bytes, str]:
    images = [a4_image(page_lines(language, n)) for n in range(pages)]
    out = io.BytesIO()
    images[0].convert("L").save(
        out,
        "PDF",
        resolution=300.0,
        save_all=True,
        append_images=[i.convert("L") for i in images[1:]],
    )
    text = " ".join(" ".join(page_lines(language, n)) for n in range(pages))
    return out.getvalue(), text


def native_pdf(language: str, pages: int) -> tuple[bytes, str]:
    writer = PdfWriter()
    for n in range(pages):
        # 45 lines of 10 pt text fit a Letter page (the helper's MediaBox).
        for page in PdfReader(io.BytesIO(text_pdf(page_lines(language, n), 10))).pages:
            writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    text = " ".join(" ".join(page_lines(language, n)) for n in range(pages))
    return out.getvalue(), text


def main(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, dict[str, object]] = {}

    expected = json.loads((FIXTURES / "expected.json").read_text(encoding="utf-8"))
    for name, truth in expected.items():
        shutil.copy(FIXTURES / name, out_dir / name)
        suffix = Path(name).suffix
        kind = "native" if name.startswith("native") else "image"
        manifest[name] = {
            "mime": MIME[suffix],
            "pages": truth.get("pages", 1),
            "kind": kind,
            "tier": "quality",
            "text": truth["text"],
        }

    def add(name: str, content: bytes, mime: str, pages: int, kind: str, text: str) -> None:
        (out_dir / name).write_bytes(content)
        manifest[name] = {"mime": mime, "pages": pages, "kind": kind, "tier": "a4", "text": text}

    for language in ("eng", "por"):
        buffer = io.BytesIO()
        a4_image(page_lines(language, 0)).convert("L").save(buffer, "PNG", dpi=(300, 300))
        add(
            f"a4-{language}.png",
            buffer.getvalue(),
            "image/png",
            1,
            "image",
            " ".join(page_lines(language, 0)),
        )
    for pages, language in ((1, "eng"), (5, "por"), (8, "eng")):
        content, text = scanned_pdf(language, pages)
        add(f"a4-{language}-scan-{pages}p.pdf", content, "application/pdf", pages, "scan", text)
    for pages, language in ((1, "eng"), (10, "por")):
        content, text = native_pdf(language, pages)
        add(f"a4-{language}-native-{pages}p.pdf", content, "application/pdf", pages, "native", text)

    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8"
    )
    total = sum(int(m["pages"]) for m in manifest.values())  # type: ignore[call-overload]
    print(f"{len(manifest)} documents, {total} pages in {out_dir}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
