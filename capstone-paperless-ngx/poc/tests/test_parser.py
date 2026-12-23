from __future__ import annotations

import base64
import hashlib
from importlib.metadata import entry_points
from pathlib import Path

import httpx
from paperless.parsers import ParserProtocol
from paperless.parsers.registry import ParserRegistry
from paperless_ocr_acl.parser import AclDocumentParser


class LegacyParser:
    name = "legacy"
    version = "1"
    author = "paperless"
    url = "https://example.invalid"

    @classmethod
    def supported_mime_types(cls) -> dict[str, str]:
        return {"application/pdf": ".pdf"}

    @classmethod
    def score(
        cls,
        mime_type: str,
        filename: str,
        path: Path | None = None,
    ) -> int | None:
        return 10 if mime_type == "application/pdf" else None

    def __init__(self, logging_group: object | None = None) -> None:
        self.parsed = False
        self.text = "Texto do parser legado Tesseract"
        self.archive_path = None

    def __enter__(self) -> LegacyParser:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        pass

    def configure(self, context) -> None:
        pass

    def parse(
        self, document_path: Path, mime_type: str, produce_archive: bool = True
    ) -> None:
        self.parsed = True

    def get_text(self) -> str:
        return self.text

    def get_date(self):
        return None

    def get_archive_path(self):
        return self.archive_path

    def get_thumbnail(self, document_path: Path, mime_type: str) -> Path:
        return document_path

    def get_page_count(self, document_path: Path, mime_type: str) -> int | None:
        return 1

    def extract_metadata(
        self, document_path: Path, mime_type: str
    ) -> list[dict[str, str]]:
        return [
            {
                "namespace": "urn:legacy",
                "prefix": "leg",
                "key": "parser",
                "value": "tesseract",
            }
        ]


def test_entry_point_is_installed_and_parser_is_selected() -> None:
    names = {ep.name for ep in entry_points(group="paperless_ngx.parsers")}
    assert "ocr_acl" in names

    registry = ParserRegistry()
    registry.register_builtin(LegacyParser)
    registry.discover()

    selected = registry.get_parser_for_file(
        "application/pdf",
        "sample.pdf",
        allow_remote=True,
    )
    assert selected is AclDocumentParser


def test_parser_satisfies_real_protocol() -> None:
    with AclDocumentParser(legacy_parser_factory=lambda _: LegacyParser()) as parser:
        assert isinstance(parser, ParserProtocol)


def test_feature_flag_disabled_preserves_legacy(
    monkeypatch,
) -> None:
    monkeypatch.setenv("OCR_ACL_ENABLED", "false")
    registry = ParserRegistry()
    registry.register_builtin(LegacyParser)
    registry.discover()

    selected = registry.get_parser_for_file(
        "application/pdf",
        "sample.pdf",
        allow_remote=True,
    )
    assert selected is LegacyParser


def test_remote_processing_option_preserves_legacy_when_disallowed() -> None:
    registry = ParserRegistry()
    registry.register_builtin(LegacyParser)
    registry.discover()

    selected = registry.get_parser_for_file(
        "application/pdf",
        "sample.pdf",
        allow_remote=False,
    )
    assert selected is LegacyParser


def test_unsupported_mime_type_is_declined() -> None:
    assert AclDocumentParser.score("text/plain", "sample.txt") is None


def test_parser_translates_and_materializes_result(tmp_path: Path) -> None:
    content = b"sample-input"
    archive = b"%PDF-1.4\n%%EOF\n"
    document = tmp_path / "sample.pdf"
    document.write_bytes(content)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "schema_version": "1.0",
                "request_id": request.headers["x-request-id"],
                "status": "succeeded",
                "text": "OCR Mock deterministic result",
                "page_count": 1,
                "input_sha256": hashlib.sha256(content).hexdigest(),
                "archive": {
                    "mime_type": "application/pdf",
                    "sha256": hashlib.sha256(archive).hexdigest(),
                    "content_base64": base64.b64encode(archive).decode("ascii"),
                },
                "warnings": ["mock_result_not_real_ocr"],
            },
        )

    with AclDocumentParser(
        transport=httpx.MockTransport(handler),
        legacy_parser_factory=lambda _: LegacyParser(),
    ) as parser:
        parser.parse(document, "application/pdf", produce_archive=True)
        assert parser.get_text() == "OCR Mock deterministic result"
        assert parser.get_page_count(document, "application/pdf") == 1
        assert parser.get_archive_path() is not None
        assert parser.get_archive_path().read_bytes() == archive
        metadata = parser.extract_metadata(document, "application/pdf")
        assert metadata[0]["key"] == "InputSHA256"
        assert parser.ocr_source == "ocr-service"


def test_parser_fallback_to_legacy_on_remote_failure(tmp_path: Path) -> None:
    """Valida que em caso de erro 500 ou indisponibilidade o parser delega ao legado."""
    content = b"sample-input"
    document = tmp_path / "sample.pdf"
    document.write_bytes(content)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "down"})

    with AclDocumentParser(
        transport=httpx.MockTransport(handler),
        legacy_parser_factory=lambda _: LegacyParser(),
        sleep=lambda _: None,
    ) as parser:
        parser.parse(document, "application/pdf", produce_archive=True)
        assert parser.get_text() == "Texto do parser legado Tesseract"
        assert parser.ocr_source == "legacy-tesseract"
        meta = parser.extract_metadata(document, "application/pdf")
        keys = [m["key"] for m in meta]
        assert "OcrSource" in keys
        assert any(
            m["value"] == "legacy-tesseract" for m in meta if m["key"] == "OcrSource"
        )
