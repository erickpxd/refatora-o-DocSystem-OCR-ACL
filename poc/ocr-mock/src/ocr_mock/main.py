"""API HTTP v1 do OCR Mock usado somente na prova de conceito."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from typing import Literal

from fastapi import FastAPI
from fastapi import File
from fastapi import Form
from fastapi import Header
from fastapi import UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import ValidationError

CONTRACT_VERSION = "1.0"
SUPPORTED_MIME_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/tiff",
}

app = FastAPI(
    title="OCR Mock API",
    version="1.0.0",
    description="Serviço determinístico da PoC; não executa OCR real.",
)


class OcrOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"]
    request_id: str = Field(min_length=1, max_length=128)
    filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=127)
    language: str = Field(min_length=2, max_length=64)
    produce_archive: bool


def _problem(
    status_code: int,
    request_id: str,
    code: str,
    message: str,
    *,
    retryable: bool = False,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        media_type="application/problem+json",
        content={
            "schema_version": CONTRACT_VERSION,
            "request_id": request_id,
            "error": {
                "code": code,
                "message": message,
                "retryable": retryable,
            },
        },
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "contract_version": CONTRACT_VERSION}


@app.post("/v1/ocr")
async def process_document(
    file: UploadFile = File(...),
    options: str = Form(...),
    authorization: str | None = Header(default=None),
    x_contract_version: str | None = Header(default=None),
    x_request_id: str | None = Header(default=None),
) -> JSONResponse:
    request_id = x_request_id or "unknown"
    expected_token = os.getenv("OCR_SERVICE_TOKEN", "")
    if not expected_token:
        return _problem(
            503,
            request_id,
            "service_misconfigured",
            "Token do serviço não configurado.",
            retryable=False,
        )

    expected_authorization = f"Bearer {expected_token}"
    if authorization is None or not hmac.compare_digest(
        authorization,
        expected_authorization,
    ):
        return _problem(
            401,
            request_id,
            "unauthorized",
            "Token de serviço ausente ou inválido.",
        )

    if x_contract_version != CONTRACT_VERSION:
        return _problem(
            400,
            request_id,
            "unsupported_contract_version",
            "Versão de contrato não suportada.",
        )

    try:
        parsed_options = OcrOptions.model_validate(json.loads(options))
    except (json.JSONDecodeError, ValidationError) as exc:
        return _problem(
            422,
            request_id,
            "invalid_options",
            f"Opções inválidas: {exc.__class__.__name__}.",
        )

    if parsed_options.request_id != request_id:
        return _problem(
            400,
            request_id,
            "request_id_mismatch",
            "request_id do header e do corpo são diferentes.",
        )
    if parsed_options.mime_type != file.content_type:
        return _problem(
            400,
            request_id,
            "mime_type_mismatch",
            "MIME type do arquivo e das opções são diferentes.",
        )
    if parsed_options.mime_type not in SUPPORTED_MIME_TYPES:
        return _problem(
            415,
            request_id,
            "unsupported_mime_type",
            "MIME type não suportado pelo OCR Mock.",
        )

    max_upload_bytes = int(os.getenv("OCR_MOCK_MAX_UPLOAD_BYTES", "10485760"))
    content = await file.read(max_upload_bytes + 1)
    if len(content) > max_upload_bytes:
        return _problem(
            413,
            request_id,
            "payload_too_large",
            "Documento excedeu o limite configurado.",
        )
    if not content:
        return _problem(400, request_id, "empty_document", "Documento vazio.")

    input_sha256 = hashlib.sha256(content).hexdigest()
    text = (
        "OCR Mock deterministic result\n"
        f"filename={parsed_options.filename}\n"
        f"mime_type={parsed_options.mime_type}\n"
        f"language={parsed_options.language}\n"
        f"sha256={input_sha256}"
    )

    archive = None
    if parsed_options.produce_archive:
        archive_content = _minimal_pdf(text)
        archive = {
            "mime_type": "application/pdf",
            "sha256": hashlib.sha256(archive_content).hexdigest(),
            "content_base64": base64.b64encode(archive_content).decode("ascii"),
        }

    return JSONResponse(
        status_code=200,
        content={
            "schema_version": CONTRACT_VERSION,
            "request_id": request_id,
            "status": "succeeded",
            "text": text,
            "page_count": 1,
            "input_sha256": input_sha256,
            "archive": archive,
            "warnings": ["mock_result_not_real_ocr"],
        },
    )


def _minimal_pdf(text: str) -> bytes:
    safe_text = (
        text.replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
        .encode("ascii", errors="replace")[:1000]
    )
    stream = b"BT /F1 10 Tf 50 760 Td (" + safe_text + b") Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n"
        + stream
        + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    document = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(len(document))
        document.extend(f"{number} 0 obj\n".encode("ascii"))
        document.extend(body)
        document.extend(b"\nendobj\n")
    xref_offset = len(document)
    document.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    document.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        document.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    document.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii"),
    )
    return bytes(document)

