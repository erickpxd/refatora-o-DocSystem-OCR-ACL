"""Tiny synthetic documents for tests (no OCR needed)."""

from __future__ import annotations

import io
import struct
import zlib

from PIL import Image
from PIL import ImageDraw
from PIL import ImageFont


def blank_pdf(pages: int) -> bytes:
    """A well-formed PDF with ``pages`` empty pages (``0`` gives a page-less PDF)."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>"]
    kids = " ".join(f"{3 + number} 0 R" for number in range(pages))
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode())
    objects.extend(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>" for _ in range(pages))
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(pdf)


def blank_png(width: int = 64, height: int = 32) -> bytes:
    """A valid, blank grayscale PNG."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + b"\xff" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def text_lines(width: int = 700, height: int = 500, mode: str = "L") -> Image.Image:
    """White page with rows of dark 'words', like a paragraph seen from far away."""
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    for row in range(10):
        top = 40 + row * 40
        x = 40
        while x < width - 80:
            word = 20 + (x * 7 + row * 13) % 50
            draw.rectangle([x, top, x + word, top + 14], fill=20)
            x += word + 14
    return image.convert(mode)


def text_pdf(lines: list[str], font_size: int = 12) -> bytes:
    """A one-page PDF whose text is a real text layer (standard Helvetica, no embedding)."""

    def escape(line: str) -> str:
        return line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    body = ["BT", f"/F1 {font_size} Tf", f"{font_size * 1.4:.1f} TL", "56 720 Td"]
    body += [f"({escape(line)}) Tj T*" for line in lines]
    body.append("ET")
    stream = "\n".join(body).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(pdf)


def ocr_png(text: str = "HELLO OCR 2026", size: int = 56) -> bytes:
    """A tiny, sharp 300 dpi image of ``text`` that Tesseract reads: the real-engine smoke input."""
    font = ImageFont.load_default(size=size)
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    left, top, right, bottom = probe.textbbox((0, 0), text, font=font)
    image = Image.new("L", (right - left + 120, bottom - top + 100), 255)
    ImageDraw.Draw(image).text((60 - left, 50 - top), text, fill=0, font=font)
    out = io.BytesIO()
    image.save(out, "PNG", dpi=(300, 300))
    return out.getvalue()


def scanned_pdf(text: str = "HELLO OCR 2026") -> bytes:
    """An image-only PDF (no text layer) of ``text``: it has to go through rendering and OCR."""
    image = Image.open(io.BytesIO(ocr_png(text)))
    out = io.BytesIO()
    image.save(out, "PDF", resolution=300.0)
    return out.getvalue()
