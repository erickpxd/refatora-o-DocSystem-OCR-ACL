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
    with AclDocumentParser() as parser:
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

    with AclDocumentParser(transport=httpx.MockTransport(handler)) as parser:
        parser.parse(document, "application/pdf", produce_archive=True)
        assert parser.get_text() == "OCR Mock deterministic result"
        assert parser.get_page_count(document, "application/pdf") == 1
        assert parser.get_archive_path() is not None
        assert parser.get_archive_path().read_bytes() == archive
        metadata = parser.extract_metadata(document, "application/pdf")
        assert metadata[0]["key"] == "InputSHA256"

