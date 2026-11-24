"""Skip logic for the tests that need the real Tesseract and Poppler.

The Docker test image has them (Dockerfile.test builds on the production image); a bare
developer machine may not, so these tests skip there instead of failing. In CI they run
inside the image, which is also where the coverage gate is measured.
"""

from __future__ import annotations

import shutil
from functools import cache

import pytest


@cache
def tesseract_ready() -> bool:
    if not (shutil.which("tesseract") and shutil.which("pdftotext") and shutil.which("pdftoppm")):
        return False
    try:
        import pytesseract

        return {"por", "eng"} <= set(pytesseract.get_languages())
    except Exception:
        return False


needs_tesseract = pytest.mark.skipif(
    not tesseract_ready(), reason="needs Tesseract (por, eng) and Poppler"
)
