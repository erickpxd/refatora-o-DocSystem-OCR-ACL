"""One Tesseract run that yields the text *and* the searchable PDF.

Building the archive used to cost a second recognition of the same page: the text came
from ``image_to_data`` and the PDF from ``image_to_pdf_or_hocr``, two full Tesseract
runs. Tesseract writes several outputs in one run (``-c tessedit_create_tsv=1 ... pdf``),
so when both come from the same image a single run produces the word table the text is
built from and the PDF whose invisible text layer is that same recognition. This halves
the OCR time of a document with an archive (docs/BENCHMARK.md) and, as a bonus, makes the
returned text and the PDF's text layer the same words by construction.

``pytesseract.run_and_get_multiple_output`` does not accept a configuration (page
segmentation mode, resolution), so this goes one level down to ``run_tesseract``, which
does. The word table is parsed by the same function ``image_to_data`` uses, so its shape
is identical.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image
from pytesseract import pytesseract

TSV_CONFIG = "-c tessedit_create_tsv=1"


def text_and_pdf(
    image: Image.Image, *, language: str, config: str, timeout: int
) -> tuple[dict[str, list[Any]], bytes]:
    """(word table as ``image_to_data`` returns it, searchable PDF) from one Tesseract run."""
    with pytesseract.save(image) as (base, input_filename):
        pytesseract.run_tesseract(
            input_filename,
            base,
            "pdf",
            language,
            config=f"{config} {TSV_CONFIG}".strip(),
            timeout=timeout,
        )
        tsv = Path(f"{base}.tsv").read_text(encoding="utf-8")
        pdf = Path(f"{base}.pdf").read_bytes()
    return pytesseract.file_to_dict(tsv, "\t", -1), pdf
