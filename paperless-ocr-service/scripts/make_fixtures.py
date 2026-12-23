"""Regenerates the OCR quality corpus in tests/fixtures/ocr (deterministic).

    python scripts/make_fixtures.py

The pages are synthetic on purpose: the text is known, so a result can be scored
against ``expected.json`` without a human reading scans, and nothing in the repo
is a real person's document. Each fixture isolates one defect real scans have:

* ``clean-eng`` / ``clean-por``  sharp 300 dpi pages, the control
* ``skewed-eng``                 the clean page rotated 9 degrees
* ``lowres-por``                 a 75 dpi page whose file declares its resolution
* ``noisy-eng``                  uneven light, grey ink, speckle, saved as JPEG
* ``multicolumn-eng``            two columns plus a heading
* ``native-text.pdf``            a PDF with a real text layer (no OCR needed)
* ``multiframe.tiff``            three pages in one TIFF
"""

from __future__ import annotations

import json
import os
import random
import sys
from pathlib import Path

from PIL import Image
from PIL import ImageDraw
from PIL import ImageFilter
from PIL import ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "fixtures" / "ocr"
sys.path.insert(0, str(ROOT / "tests"))

from documents import text_pdf  # noqa: E402

DPI = 300
FONT_PX = 40  # ~10 pt at 300 dpi
PAGE = (2000, 1150)
# A TrueType font with the Portuguese accents (Pillow's built-in font draws boxes for
# them). The committed fixtures were drawn with Liberation Sans; any other font works
# but changes the pixels, so regenerate the numbers in docs/ocr-quality.md too.
FONT_PATHS = (
    os.environ.get("FIXTURE_FONT", ""),
    "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Regular.ttf",  # Fedora
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",  # Debian, Ubuntu
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf",
)
MARGIN = 110

ENG = [
    "The quarterly report shows that revenue grew by twelve percent while",
    "operating costs remained stable. Customers renewed their contracts earlier",
    "than expected, and the support team closed most tickets within a day.",
    "Management plans to open a second office next spring and to hire",
    "additional engineers for the new data platform.",
]
POR = [
    "O relatório trimestral mostra que a receita cresceu doze por cento,",
    "enquanto os custos operacionais permaneceram estáveis. Os clientes",
    "renovaram os contratos antes do previsto e a equipe de suporte resolveu",
    "quase todos os chamados em um dia. A direção pretende abrir uma segunda",
    "unidade na primavera e contratar mais engenheiros para a nova plataforma.",
]
COLUMN_A = [
    "Invoice processing",
    "Each invoice is scanned",
    "and matched with its",
    "purchase order before",
    "payment is approved by",
    "the finance department.",
]
COLUMN_B = [
    "Archive retention",
    "Signed contracts are kept",
    "for ten years and then",
    "reviewed by the legal",
    "team before they are",
    "securely destroyed.",
]
HEADING = "Annual Operations Summary"
NATIVE_PDF = [
    "Service agreement between the supplier and the customer.",
    "The supplier delivers the documents within five business days.",
    "Payment is due thirty days after the invoice date.",
    "Contrato de prestacao de servicos entre as partes.",
]


def font(size: int = FONT_PX) -> ImageFont.FreeTypeFont:
    for path in FONT_PATHS:
        if path and Path(path).is_file():
            return ImageFont.truetype(path, size)
    raise SystemExit("no TrueType font found: set FIXTURE_FONT to one with Latin accents")


def page(lines: list[str], size: tuple[int, int] = PAGE) -> Image.Image:
    image = Image.new("L", size, 250)
    draw = ImageDraw.Draw(image)
    y = MARGIN
    for line in lines:
        draw.text((MARGIN, y), line, fill=25, font=font())
        y += int(FONT_PX * 1.55)
    image.info["dpi"] = (DPI, DPI)
    return image


def save(image: Image.Image, name: str, dpi: int = DPI) -> None:
    image.save(OUT / name, dpi=(dpi, dpi), optimize=True)


def skewed(lines: list[str], degrees: float) -> Image.Image:
    rotated = page(lines).rotate(degrees, resample=Image.Resampling.BICUBIC, fillcolor=250)
    return rotated.filter(ImageFilter.GaussianBlur(0.6))


def noisy(
    lines: list[str], density: int = 25, blur: float = 0.8, ink_level: int = 100
) -> Image.Image:
    """Grey ink, light falling off to one side, salt-and-pepper speckle and a soft focus."""
    rng = random.Random(7)
    size = (PAGE[0], 700)
    image = page(lines, size)
    width, height = size
    # Smooth shading, light on the left to a shadow on the right edge of the page.
    shade = Image.linear_gradient("L").rotate(90).resize(size)  # 255 on the left to 0
    paper = shade.point(lambda v: 205 + v // 6)
    ink = image.point(lambda v: ink_level if v < 128 else 255)
    page_pixels = Image.composite(
        paper, ink.point(lambda v: v), ink.point(lambda v: 255 if v == 255 else 0)
    )
    pixels = page_pixels.load()
    assert pixels is not None
    for _ in range(width * height // density):
        pixels[rng.randrange(width), rng.randrange(height)] = rng.choice((0, 255))
    result = page_pixels.filter(ImageFilter.GaussianBlur(blur))
    result.info["dpi"] = (DPI, DPI)
    return result


def multicolumn() -> Image.Image:
    image = Image.new("L", PAGE, 250)
    draw = ImageDraw.Draw(image)
    draw.text((MARGIN, 90), HEADING, fill=25, font=font(62))
    for x, column in ((MARGIN, COLUMN_A), (1080, COLUMN_B)):
        y = 260
        for line in column:
            draw.text((x, y), line, fill=25, font=font())
            y += int(FONT_PX * 1.55)
    image.info["dpi"] = (DPI, DPI)
    return image


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    clean_eng, clean_por = page(ENG), page(POR)
    save(clean_eng, "clean-eng.png")
    save(clean_por, "clean-por.png")
    save(skewed(ENG, 9.0), "skewed-eng.png")
    lowres = page(POR).resize((PAGE[0] // 4, PAGE[1] // 4), Image.Resampling.LANCZOS)
    save(lowres, "lowres-por.png", dpi=75)
    noisy(ENG).save(OUT / "noisy-eng.jpg", quality=82, dpi=(DPI, DPI))
    save(multicolumn(), "multicolumn-eng.png")
    (OUT / "native-text.pdf").write_bytes(text_pdf(NATIVE_PDF))
    frames = [clean_eng, clean_por.copy(), skewed(ENG, -2.5)]
    frames[0].save(
        OUT / "multiframe.tiff",
        save_all=True,
        append_images=frames[1:],
        compression="tiff_adobe_deflate",
        dpi=(DPI, DPI),
    )
    expected = {
        "clean-eng.png": {"language": "eng", "text": " ".join(ENG)},
        "clean-por.png": {"language": "por", "text": " ".join(POR)},
        "skewed-eng.png": {"language": "eng", "text": " ".join(ENG)},
        "lowres-por.png": {"language": "por", "text": " ".join(POR)},
        "noisy-eng.jpg": {"language": "eng", "text": " ".join(ENG)},
        "multicolumn-eng.png": {
            "language": "eng",
            "text": " ".join([HEADING, *COLUMN_A, *COLUMN_B]),
            "lines": 1 + len(COLUMN_A),  # heading + the (aligned) rows of the columns
        },
        "native-text.pdf": {"language": "eng", "text": " ".join(NATIVE_PDF)},
        "multiframe.tiff": {
            "language": "por+eng",
            "text": " ".join([*ENG, *POR, *ENG]),
            "pages": 3,
        },
    }
    (OUT / "expected.json").write_text(
        json.dumps(expected, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
