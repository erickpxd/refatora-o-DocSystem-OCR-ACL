"""Does the invisible text layer of a searchable PDF sit on the words of its picture?

``pdftotext -bbox`` gives every word of the text layer with its box in PDF points; the
page is rendered with Poppler and the share of dark pixels that fall inside those boxes
is the *coverage*. An aligned layer covers the ink almost completely; shift the very same
boxes by a few points and the coverage drops, which is what the tests assert.

Tesseract's text layer uses a glyph-less font whose advance widths Poppler only
approximates, so a word's right edge can fall short of the printed word while its left
edge and its vertical band are exact. The test therefore measures per *line* (the first
word's left edge to the last word's right edge), not per word.
"""

from __future__ import annotations

import html
import re
import subprocess
from dataclasses import dataclass

from pdf2image import convert_from_bytes
from PIL import Image
from PIL import ImageChops
from PIL import ImageDraw

INK_BELOW = 140
# Half a line pitch at 10 pt text: moves a line box onto the gap between two lines.
SHIFT_PT = 6.0
_WORD = re.compile(
    r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>'
)
_PAGE = re.compile(r"<page ")


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    left: float
    top: float
    right: float
    bottom: float


def pages_of_words(pdf: bytes) -> list[list[Word]]:
    """The words of the text layer, page by page."""
    out = subprocess.run(
        ["pdftotext", "-bbox", "-", "-"], input=pdf, capture_output=True, check=True
    ).stdout.decode("utf-8")
    pages = []
    for chunk in _PAGE.split(out)[1:]:
        pages.append(
            [
                Word(html.unescape(text), float(x0), float(y0), float(x1), float(y1))
                for x0, y0, x1, y1, text in _WORD.findall(chunk)
            ]
        )
    return pages


def lines(words: list[Word]) -> list[Word]:
    """One box per text line: the words that share a baseline, left to right."""
    rows: dict[float, list[Word]] = {}
    for word in words:
        rows.setdefault(round(word.bottom * 2) / 2, []).append(word)
    return [
        Word(
            " ".join(w.text for w in sorted(row, key=lambda w: w.left)),
            min(w.left for w in row),
            min(w.top for w in row),
            max(w.right for w in row),
            max(w.bottom for w in row),
        )
        for row in rows.values()
    ]


def render(pdf: bytes, page: int, dpi: int = 144) -> Image.Image:
    return convert_from_bytes(pdf, dpi=dpi, first_page=page, last_page=page, grayscale=True)[0]


def coverage(
    image: Image.Image, words: list[Word], dpi: int = 144, shift: tuple[float, float] = (0, 0)
) -> float:
    """Share of the page's ink inside the word boxes (moved by ``shift`` points)."""
    scale = dpi / 72
    ink = image.convert("L").point(lambda v: 255 if v < INK_BELOW else 0).convert("1")
    mask = Image.new("1", image.size, 0)
    draw = ImageDraw.Draw(mask)
    for w in words:
        draw.rectangle(
            [
                (w.left + shift[0]) * scale,
                (w.top + shift[1]) * scale,
                (w.right + shift[0]) * scale,
                (w.bottom + shift[1]) * scale,
            ],
            fill=1,
        )
    total = ink.histogram()[255]
    if total == 0:
        return 0.0
    return ImageChops.logical_and(ink, mask).histogram()[255] / total


def overlay(image: Image.Image, words: list[Word], dpi: int = 144) -> Image.Image:
    """The rendered page with the text layer's word boxes drawn on it."""
    scale = dpi / 72
    picture = image.convert("RGB")
    layer = Image.new("RGBA", picture.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for w in words:
        box = [w.left * scale, w.top * scale, w.right * scale, w.bottom * scale]
        draw.rectangle(box, fill=(255, 0, 0, 55), outline=(220, 0, 0, 255), width=1)
    return Image.alpha_composite(picture.convert("RGBA"), layer).convert("RGB")
