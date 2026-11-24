"""Motor de OCR baseado em Tesseract, Pillow e pypdf/pdf2image."""

from __future__ import annotations

import base64
import concurrent.futures
import contextvars
import hashlib
import io
import logging
from collections import deque
from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Iterator
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pytesseract
from opentelemetry import trace
from opentelemetry.trace import Span
from opentelemetry.trace import Status
from opentelemetry.trace import StatusCode
from opentelemetry.util.types import AttributeValue
from pdf2image import convert_from_bytes
from pdf2image.exceptions import PDFPageCountError
from pdf2image.exceptions import PDFSyntaxError
from PIL import Image
from PIL import ImageSequence
from pypdf import PdfReader
from pypdf import PdfWriter

from ocr_service import layout
from ocr_service import tesseract
from ocr_service.preprocess import Prepared
from ocr_service.preprocess import QualityConfig
from ocr_service.preprocess import declared_dpi
from ocr_service.preprocess import prepare
from ocr_service.schemas import BinaryArtifact
from ocr_service.schemas import OcrMetadata
from ocr_service.schemas import OcrPageMetadata
from ocr_service.tracing import tracer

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


@contextmanager
def _step(name: str, attributes: Mapping[str, AttributeValue]) -> Iterator[Span]:
    """A child span of the current one.

    A rejected document is the caller's problem, so it only gets ``ocr.error_code``;
    any other exception is recorded and marks the span as failed.
    """
    with tracer.start_as_current_span(
        name,
        attributes=attributes,
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield span
        except DocumentRejectedError as exc:
            span.set_attribute("ocr.error_code", exc.code)
            raise
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            raise


@dataclass(slots=True)
class _PageRead:
    text: str
    word_count: int
    mean_confidence: float | None
    confidences: list[float]


def _read_page(ocr_data: Mapping[str, list[Any]], preserve_layout: bool) -> _PageRead:
    words: list[tuple[int, str]] = []
    confidences: list[float] = []
    for index, (word, conf) in enumerate(zip(ocr_data["text"], ocr_data["conf"], strict=True)):
        if str(conf).strip() not in {"-1", ""}:
            try:
                value = float(conf)
                if value >= 0:
                    confidences.append(value)
            except ValueError:
                pass
        if word and word.strip():
            words.append((index, word.strip()))
    if preserve_layout:
        text = layout.assemble(ocr_data, words)
    else:
        text = " ".join(word for _, word in words).strip()
    mean = round(sum(confidences) / len(confidences), 2) if confidences else None
    return _PageRead(text, len(words), mean, confidences)


@dataclass(slots=True)
class _PageOutput:
    index: int
    page: _PageRead
    layer: bytes | None
    warning: str | None
    applied: set[str]


class OcrEngine:
    def __init__(
        self,
        timeout_seconds: int = 30,
        max_pages: int = 50,
        quality: QualityConfig | None = None,
        page_parallelism: int = 1,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._max_pages = max_pages
        self._page_parallelism = max(1, page_parallelism)
        self._quality = quality or QualityConfig()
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
        with tracer.start_as_current_span(
            "ocr.engine.process",
            attributes={"ocr.mime_type": mime_type, "ocr.produce_archive": produce_archive},
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                warnings: list[str] = []
                clean_lang = self._validate_language(language, warnings)
                span.set_attribute("ocr.language", clean_lang)

                if mime_type == "application/pdf":
                    result = self._process_pdf(content, clean_lang, produce_archive, warnings)
                elif mime_type.startswith("image/"):
                    result = self._process_image(
                        content, mime_type, clean_lang, produce_archive, warnings
                    )
                else:
                    raise ValueError(f"MIME type não suportado: {mime_type}")
            except DocumentRejectedError as exc:
                # The caller's document, not a fault of the service: no error status.
                span.set_attribute("ocr.outcome", "rejected")
                span.set_attribute("ocr.error_code", exc.code)
                raise
            except Exception as exc:
                span.set_attribute("ocr.outcome", "failed")
                span.set_attribute("ocr.error_code", "engine_error")
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
                raise
            span.set_attribute("ocr.outcome", "succeeded")
            span.set_attribute("ocr.page_count", result.page_count)
            span.set_attribute("ocr.warning_count", len(result.warnings))
            if result.metadata.mean_confidence is not None:
                span.set_attribute("ocr.mean_confidence", result.metadata.mean_confidence)
            return result

    def _validate_language(self, language: str, warnings: list[str]) -> str:
        try:
            available = pytesseract.get_languages()
        except Exception:
            available = ["por", "eng", "osd"]
        # "osd" is the orientation model, not a language: `-l osd` makes Tesseract fail.
        available = [name for name in available if name != "osd"]

        # Accepts "por", "por+eng" and "por,eng"
        parts = [p.strip() for p in language.replace(",", "+").split("+") if p.strip()]
        valid_parts = [p for p in parts if p in available]
        if not valid_parts:
            fallback = "por" if "por" in available else (available[0] if available else "eng")
            warnings.append(f"Idioma(s) '{language}' não instalados; usando '{fallback}'.")
            return fallback
        chosen = "+".join(valid_parts)
        dropped = [p for p in parts if p not in available]
        if dropped:  # a partly unknown request must not be answered silently
            warnings.append(f"Idioma(s) '{'+'.join(dropped)}' não instalados; usando '{chosen}'.")
        return chosen

    def _prepare(self, image: Image.Image, page: int, applied: set[str]) -> Prepared:
        if not self._quality.preprocessing:
            return prepare(image, self._quality)
        with _step("ocr.preprocess", {"ocr.page": page}) as span:
            prepared = prepare(image, self._quality)
            applied.update(prepared.steps)
            span.set_attribute("ocr.steps", ",".join(prepared.steps))
            if prepared.skew_degrees is not None:
                span.set_attribute("ocr.skew_degrees", prepared.skew_degrees)
        return prepared

    def _read(self, image: Image.Image, language: str, page: int) -> _PageRead:
        with _step("ocr.tesseract", {"ocr.page": page, "ocr.language": language}):
            ocr_data = pytesseract.image_to_data(
                image,
                lang=language,
                output_type=pytesseract.Output.DICT,
                config=self._quality.tesseract_config,
                timeout=self._timeout_seconds,
            )
        return _read_page(ocr_data, self._quality.preserve_layout)

    def _archive_config(self, image: Image.Image, default_dpi: int | None) -> str:
        # pytesseract hands Tesseract a PNG without a resolution, and it then assumes
        # 70 dpi: an A4 scan became a 28-inch page. Telling it the real resolution sets
        # the page size of the PDF (the image and the text layer scale together).
        dpi = declared_dpi(image) or default_dpi
        return " ".join(
            part for part in (self._quality.tesseract_config, f"--dpi {dpi}" if dpi else "") if part
        )

    def _searchable_pdf(
        self, image: Image.Image, language: str, default_dpi: int | None = None
    ) -> bytes:
        return bytes(
            pytesseract.image_to_pdf_or_hocr(
                image,
                lang=language,
                extension="pdf",
                config=self._archive_config(image, default_dpi),
                timeout=self._timeout_seconds,
            )
        )

    def _recognize(
        self,
        prepared: Prepared,
        language: str,
        page: int,
        want_archive: bool,
        default_dpi: int | None,
    ) -> tuple[_PageRead, bytes | None, str | None]:
        """The page's text, its searchable PDF (if asked) and a warning if that failed.

        When Tesseract reads the very image the PDF is built from, one run gives both. If
        denoise or binarize made it read a different copy, the text keeps coming from that
        copy and the PDF from the picture, two runs, as before. If the combined run fails
        the text is read again alone: a broken archive must not lose the text.
        """
        if not want_archive:
            return self._read(prepared.ocr, language, page), None, None
        if prepared.ocr is prepared.display:
            try:
                with _step(
                    "ocr.tesseract",
                    {"ocr.page": page, "ocr.language": language, "ocr.archive": True},
                ):
                    data, layer = tesseract.text_and_pdf(
                        prepared.display,
                        language=language,
                        config=self._archive_config(prepared.display, default_dpi),
                        timeout=self._timeout_seconds,
                    )
                return _read_page(data, self._quality.preserve_layout), layer, None
            except Exception as exc:
                return (
                    self._read(prepared.ocr, language, page),
                    None,
                    f"Falha ao gerar a camada pesquisável da pág {page}: {exc}",
                )
        page_read = self._read(prepared.ocr, language, page)
        try:
            with _step("ocr.archive.page", {"ocr.page": page}):
                return (
                    page_read,
                    self._searchable_pdf(prepared.display, language, default_dpi),
                    None,
                )
        except Exception as exc:
            return page_read, None, f"Falha ao gerar a camada pesquisável da pág {page}: {exc}"

    def _annotate(self, applied: set[str]) -> None:
        """Records the preprocessing that actually ran on the engine span."""
        if applied:
            trace.get_current_span().set_attribute("ocr.preprocess", ",".join(sorted(applied)))

    def _process_image(
        self,
        content: bytes,
        mime_type: str,
        language: str,
        produce_archive: bool,
        warnings: list[str],
    ) -> ProcessingResult:
        with _step("ocr.parse", {"ocr.mime_type": mime_type}) as parse:
            try:
                img = Image.open(io.BytesIO(content))
                frames = int(getattr(img, "n_frames", 1))
                if frames > self._max_pages:
                    raise DocumentRejectedError(
                        TOO_MANY_PAGES,
                        f"A imagem contém {frames} quadros; o limite configurado é "
                        f"{self._max_pages}.",
                    )
                img.load()  # decode now, so a corrupt image is rejected here
            except (DocumentRejectedError, MemoryError):
                raise  # our own verdict, or a fault of the service and not of the document
            except Exception as exc:
                # Pillow signals a damaged file in many ways (OSError, SyntaxError, EOFError,
                # TypeError "Missing dimensions", struct.error...), and all of them mean the
                # same: the document cannot be read, and retrying it will not help.
                raise DocumentRejectedError(
                    INVALID_DOCUMENT, f"Imagem ilegível ou corrompida: {exc}"
                ) from exc
            parse.set_attribute("ocr.page_count", frames)
        if frames > 1:
            return self._process_frames(img, frames, language, produce_archive, warnings)

        applied: set[str] = set()
        prepared = self._prepare(img, 1, applied)
        page, layer, warning = self._recognize(prepared, language, 1, produce_archive, None)
        self._annotate(applied)
        if warning:
            warnings.append(warning)

        archive_artifact = None
        if layer is not None:
            with _step("ocr.archive", {"ocr.language": language}):
                archive_artifact = BinaryArtifact(
                    mime_type="application/pdf",
                    sha256=hashlib.sha256(layer).hexdigest(),
                    content_base64=base64.b64encode(layer).decode("ascii"),
                )

        metadata = OcrMetadata(
            engine="tesseract",
            engine_version=self._version,
            languages=language.split("+"),
            mean_confidence=page.mean_confidence,
            pages=[
                OcrPageMetadata(
                    page=1,
                    source="ocr",
                    mean_confidence=page.mean_confidence,
                    word_count=page.word_count,
                )
            ],
        )
        return ProcessingResult(
            text=page.text,
            page_count=1,
            archive=archive_artifact,
            metadata=metadata,
            warnings=warnings,
        )

    def _process_frames(
        self,
        img: Image.Image,
        frames: int,
        language: str,
        produce_archive: bool,
        warnings: list[str],
    ) -> ProcessingResult:
        """A multi-frame image (TIFF): every frame is a page, read one at a time."""

        def pages() -> Iterator[Image.Image]:
            for number, frame in enumerate(ImageSequence.Iterator(img), start=1):
                try:
                    frame.load()
                    yield frame.copy()
                except MemoryError:
                    raise
                except Exception as exc:
                    raise DocumentRejectedError(
                        INVALID_DOCUMENT, f"Quadro {number} ilegível ou corrompido: {exc}"
                    ) from exc

        applied: set[str] = set()
        texts, pages_meta, confidences, archive = self._read_pages(
            pages(), language, produce_archive, warnings, applied
        )
        self._annotate(applied)
        overall = round(sum(confidences) / len(confidences), 2) if confidences else None
        metadata = OcrMetadata(
            engine="tesseract",
            engine_version=self._version,
            languages=language.split("+"),
            mean_confidence=overall,
            pages=pages_meta,
        )
        return ProcessingResult(
            text="\n\n".join(texts).strip(),
            page_count=frames,
            archive=archive,
            metadata=metadata,
            warnings=warnings,
        )

    def _ocr_page(
        self,
        idx: int,
        img: Image.Image,
        language: str,
        produce_archive: bool,
        default_dpi: int | None,
    ) -> _PageOutput:
        applied: set[str] = set()
        prepared = self._prepare(img, idx, applied)
        page, layer, warning = self._recognize(
            prepared, language, idx, produce_archive, default_dpi
        )
        return _PageOutput(idx, page, layer, warning, applied)

    def _run_pages(
        self, images: Iterable[Image.Image], work: Callable[[int, Image.Image], _PageOutput]
    ) -> list[_PageOutput]:
        """``work`` on every page, in order, ``page_parallelism`` pages at a time.

        Tesseract runs as a subprocess, so threads give real parallelism. The pages come
        out in page order, at most twice the parallelism is in flight (a 50-frame TIFF is
        not loaded at once), the caller's trace context follows each page into its thread,
        and the first failure stops the pages not yet started.
        """
        if self._page_parallelism <= 1:
            return [work(idx, img) for idx, img in enumerate(images, start=1)]
        done: list[_PageOutput] = []
        pending: deque[concurrent.futures.Future[_PageOutput]] = deque()
        pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=self._page_parallelism, thread_name_prefix="ocr-page"
        )
        try:
            for idx, img in enumerate(images, start=1):
                pending.append(pool.submit(contextvars.copy_context().run, work, idx, img))
                if len(pending) >= 2 * self._page_parallelism:
                    done.append(pending.popleft().result())
            done.extend(future.result() for future in pending)
        except BaseException:
            pool.shutdown(wait=True, cancel_futures=True)
            raise
        pool.shutdown(wait=True)
        return done

    def _read_pages(
        self,
        images: Iterable[Image.Image],
        language: str,
        produce_archive: bool,
        warnings: list[str],
        applied: set[str],
        default_dpi: int | None = None,
    ) -> tuple[list[str], list[OcrPageMetadata], list[float], BinaryArtifact | None]:
        """OCR of rendered pages or image frames, plus one merged searchable PDF."""
        outputs = self._run_pages(
            images,
            lambda idx, img: self._ocr_page(idx, img, language, produce_archive, default_dpi),
        )
        page_texts: list[str] = []
        pages_meta: list[OcrPageMetadata] = []
        all_confidences: list[float] = []
        pdf_writer = PdfWriter()

        for output in outputs:
            applied.update(output.applied)
            page = output.page
            page_texts.append(page.text)
            if page.mean_confidence is not None:
                all_confidences.append(page.mean_confidence)
            pages_meta.append(
                OcrPageMetadata(
                    page=output.index,
                    source="ocr",
                    mean_confidence=page.mean_confidence,
                    word_count=page.word_count,
                )
            )
            if output.warning:
                warnings.append(output.warning)
            if output.layer is not None:
                try:
                    for layer in PdfReader(io.BytesIO(output.layer)).pages:
                        pdf_writer.add_page(layer)
                except Exception as exc:
                    warnings.append(f"Erro gerando camada pesquisável pág {output.index}: {exc}")

        archive_artifact = None
        if produce_archive and len(pdf_writer.pages) > 0:
            with _step("ocr.archive", {"ocr.source": "ocr"}):
                out_buf = io.BytesIO()
                pdf_writer.write(out_buf)
                out_bytes = out_buf.getvalue()
                archive_artifact = BinaryArtifact(
                    mime_type="application/pdf",
                    sha256=hashlib.sha256(out_bytes).hexdigest(),
                    content_base64=base64.b64encode(out_bytes).decode("ascii"),
                )
        return page_texts, pages_meta, all_confidences, archive_artifact

    def _process_pdf(
        self,
        content: bytes,
        language: str,
        produce_archive: bool,
        warnings: list[str],
    ) -> ProcessingResult:
        with _step("ocr.parse", {"ocr.mime_type": "application/pdf"}) as parse:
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
            parse.set_attribute("ocr.page_count", total_pages)
            parse.set_attribute("ocr.has_text_layer", has_native_text)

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
                with _step("ocr.archive", {"ocr.source": "text_layer"}):
                    sha = hashlib.sha256(content).hexdigest()
                    archive_artifact = BinaryArtifact(
                        mime_type="application/pdf",
                        sha256=sha,
                        content_base64=base64.b64encode(content).decode("ascii"),
                    )
        else:
            # PDF escaneado (requer renderização das páginas e OCR Tesseract)
            try:
                with _step("ocr.render", {"ocr.page_count": total_pages}):
                    images = convert_from_bytes(content, dpi=self._quality.render_dpi)
            except (PDFPageCountError, PDFSyntaxError) as exc:
                raise DocumentRejectedError(
                    INVALID_DOCUMENT, f"PDF não pôde ser renderizado: {exc}"
                ) from exc
            applied: set[str] = set()
            page_texts, pages_meta, all_confidences, archive_artifact = self._read_pages(
                images,
                language,
                produce_archive,
                warnings,
                applied,
                default_dpi=self._quality.render_dpi,
            )
            self._annotate(applied)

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
