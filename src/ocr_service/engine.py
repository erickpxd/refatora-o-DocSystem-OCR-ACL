"""Motor de OCR baseado em Tesseract, Pillow e pypdf/pdf2image."""

from __future__ import annotations

import base64
import hashlib
import io
import logging
from dataclasses import dataclass

import pytesseract
from pdf2image import convert_from_bytes
from pdf2image.exceptions import PDFPageCountError
from pdf2image.exceptions import PDFSyntaxError
from PIL import Image
from PIL import UnidentifiedImageError
from pypdf import PdfReader
from pypdf import PdfWriter

from ocr_service.schemas import BinaryArtifact
from ocr_service.schemas import OcrMetadata
from ocr_service.schemas import OcrPageMetadata

logger = logging.getLogger("ocr_service")

# Codes of the deterministic rejections below. They map to 422 in the API and are
# never retryable: the same document fails the same way every time.
TOO_MANY_PAGES = "too_many_pages"
INVALID_DOCUMENT = "invalid_document"


class DocumentRejectedError(Exception):
    """The document itself is the problem (limit exceeded, corrupt, unreadable).

    Anything else that escapes the engine (a Tesseract timeout, a missing
    binary, an unexpected bug) is an engine failure and stays retryable.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(slots=True)
class ProcessingResult:
    text: str
    page_count: int
    archive: BinaryArtifact | None
    metadata: OcrMetadata
    warnings: list[str]


class OcrEngine:
    def __init__(self, timeout_seconds: int = 30, max_pages: int = 50) -> None:
        self._timeout_seconds = timeout_seconds
        self._max_pages = max_pages
        self._version = self._detect_version()

    def _detect_version(self) -> str:
        try:
            return str(pytesseract.get_tesseract_version())
        except Exception:
            return "unknown"

    def check_health(self) -> dict[str, str | bool | list[str]]:
        try:
            langs = pytesseract.get_languages()
            return {
                "available": True,
                "version": self._version,
                "languages": langs,
            }
        except Exception as exc:
            return {
                "available": False,
                "error": str(exc),
                "languages": [],
            }

    def process(
        self,
        content: bytes,
        mime_type: str,
        language: str = "por",
        produce_archive: bool = True,
    ) -> ProcessingResult:
        warnings: list[str] = []
        clean_lang = self._validate_language(language, warnings)

        if mime_type == "application/pdf":
            return self._process_pdf(content, clean_lang, produce_archive, warnings)
        elif mime_type.startswith("image/"):
            return self._process_image(content, mime_type, clean_lang, produce_archive, warnings)
        else:
            raise ValueError(f"MIME type não suportado: {mime_type}")

    def _validate_language(self, language: str, warnings: list[str]) -> str:
        try:
            available = pytesseract.get_languages()
        except Exception:
            available = ["por", "eng", "osd"]

        # Converte formatos como "por+eng" ou "por"
        parts = [p.strip() for p in language.replace(",", "+").split("+") if p.strip()]
        valid_parts = [p for p in parts if p in available]
        if not valid_parts:
            fallback = "por" if "por" in available else (available[0] if available else "eng")
            warnings.append(f"Idioma(s) '{language}' não instalados; usando '{fallback}'.")
            return fallback
        return "+".join(valid_parts)

    def _process_image(
        self,
        content: bytes,
        mime_type: str,
        language: str,
        produce_archive: bool,
        warnings: list[str],
    ) -> ProcessingResult:
        try:
            img = Image.open(io.BytesIO(content))
            img.load()  # decode now, so a corrupt image is rejected here
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
            raise DocumentRejectedError(
                INVALID_DOCUMENT, f"Imagem ilegível ou corrompida: {exc}"
            ) from exc
        ocr_data = pytesseract.image_to_data(
            img,
            lang=language,
            output_type=pytesseract.Output.DICT,
            timeout=self._timeout_seconds,
        )

        text_pieces: list[str] = []
        confidences: list[float] = []
        for word, conf in zip(ocr_data["text"], ocr_data["conf"], strict=True):
            if str(conf).strip() not in {"-1", ""}:
                try:
                    c = float(conf)
                    if c >= 0:
                        confidences.append(c)
                except ValueError:
                    pass
            if word and word.strip():
                text_pieces.append(word.strip())

        extracted_text = " ".join(text_pieces).strip()
        mean_conf = round(sum(confidences) / len(confidences), 2) if confidences else None

        pages_meta = [
            OcrPageMetadata(
                page=1,
                source="ocr",
                mean_confidence=mean_conf,
                word_count=len(text_pieces),
            )
        ]

        archive_artifact = None
        if produce_archive:
            try:
                pdf_bytes = pytesseract.image_to_pdf_or_hocr(
                    img,
                    lang=language,
                    extension="pdf",
                    timeout=self._timeout_seconds,
                )
                sha = hashlib.sha256(pdf_bytes).hexdigest()
                archive_artifact = BinaryArtifact(
                    mime_type="application/pdf",
                    sha256=sha,
                    content_base64=base64.b64encode(pdf_bytes).decode("ascii"),
                )
            except Exception as exc:
                warnings.append(f"Falha ao gerar PDF/A pesquisável: {exc}")

        metadata = OcrMetadata(
            engine="tesseract",
            engine_version=self._version,
            languages=language.split("+"),
            mean_confidence=mean_conf,
            pages=pages_meta,
        )

        return ProcessingResult(
            text=extracted_text,
            page_count=1,
            archive=archive_artifact,
            metadata=metadata,
            warnings=warnings,
        )

    def _process_pdf(
        self,
        content: bytes,
        language: str,
        produce_archive: bool,
        warnings: list[str],
    ) -> ProcessingResult:
        try:
            reader = PdfReader(io.BytesIO(content))
            total_pages = len(reader.pages)  # also fails for encrypted PDFs
        except Exception as exc:
            raise DocumentRejectedError(
                INVALID_DOCUMENT, f"PDF ilegível, protegido ou corrompido: {exc}"
            ) from exc
        if total_pages == 0:
            raise DocumentRejectedError(INVALID_DOCUMENT, "PDF não contém páginas legíveis.")
        if total_pages > self._max_pages:
            raise DocumentRejectedError(
                TOO_MANY_PAGES,
                f"PDF contém {total_pages} páginas; limite configurado é {self._max_pages}.",
            )

        page_texts: list[str] = []
        pages_meta: list[OcrPageMetadata] = []
        all_confidences: list[float] = []

        # Tenta verificar se o PDF já contém camada de texto nativa extraível
        has_native_text = False
        native_texts: list[str] = []
        for p in reader.pages:
            t = (p.extract_text() or "").strip()
            native_texts.append(t)
            if len(t) > 20:
                has_native_text = True

        archive_artifact = None

        if has_native_text:
            # PDF nativo (vetorial/digital)
            for idx, text in enumerate(native_texts, start=1):
                words = text.split()
                page_texts.append(text)
                pages_meta.append(
                    OcrPageMetadata(
                        page=idx,
                        source="text_layer",
                        mean_confidence=100.0,
                        word_count=len(words),
                    )
                )
                all_confidences.append(100.0)

            if produce_archive:
                sha = hashlib.sha256(content).hexdigest()
                archive_artifact = BinaryArtifact(
                    mime_type="application/pdf",
                    sha256=sha,
                    content_base64=base64.b64encode(content).decode("ascii"),
                )
        else:
            # PDF escaneado (requer renderização das páginas e OCR Tesseract)
            try:
                images = convert_from_bytes(content)
            except (PDFPageCountError, PDFSyntaxError) as exc:
                raise DocumentRejectedError(
                    INVALID_DOCUMENT, f"PDF não pôde ser renderizado: {exc}"
                ) from exc
            pdf_writer = PdfWriter()

            for idx, img in enumerate(images, start=1):
                ocr_data = pytesseract.image_to_data(
                    img,
                    lang=language,
                    output_type=pytesseract.Output.DICT,
                    timeout=self._timeout_seconds,
                )
                page_words: list[str] = []
                confs: list[float] = []
                for w, c in zip(ocr_data["text"], ocr_data["conf"], strict=True):
                    if str(c).strip() not in {"-1", ""}:
                        try:
                            cf = float(c)
                            if cf >= 0:
                                confs.append(cf)
                        except ValueError:
                            pass
                    if w and w.strip():
                        page_words.append(w.strip())

                page_text = " ".join(page_words).strip()
                page_texts.append(page_text)
                p_conf = round(sum(confs) / len(confs), 2) if confs else None
                if p_conf is not None:
                    all_confidences.append(p_conf)

                pages_meta.append(
                    OcrPageMetadata(
                        page=idx,
                        source="ocr",
                        mean_confidence=p_conf,
                        word_count=len(page_words),
                    )
                )

                if produce_archive:
                    try:
                        single_page_pdf = pytesseract.image_to_pdf_or_hocr(
                            img,
                            lang=language,
                            extension="pdf",
                            timeout=self._timeout_seconds,
                        )
                        p_reader = PdfReader(io.BytesIO(single_page_pdf))
                        for page in p_reader.pages:
                            pdf_writer.add_page(page)
                    except Exception as exc:
                        warnings.append(f"Erro gerando camada pesquisável pág {idx}: {exc}")

            if produce_archive and len(pdf_writer.pages) > 0:
                out_buf = io.BytesIO()
                pdf_writer.write(out_buf)
                out_bytes = out_buf.getvalue()
                archive_artifact = BinaryArtifact(
                    mime_type="application/pdf",
                    sha256=hashlib.sha256(out_bytes).hexdigest(),
                    content_base64=base64.b64encode(out_bytes).decode("ascii"),
                )

        full_text = "\n\n".join(page_texts).strip()
        overall_conf = (
            round(sum(all_confidences) / len(all_confidences), 2) if all_confidences else None
        )

        metadata = OcrMetadata(
            engine="tesseract",
            engine_version=self._version,
            languages=language.split("+"),
            mean_confidence=overall_conf,
            pages=pages_meta,
        )

        return ProcessingResult(
            text=full_text,
            page_count=total_pages,
            archive=archive_artifact,
            metadata=metadata,
            warnings=warnings,
        )
