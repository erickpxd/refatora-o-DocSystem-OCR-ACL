"""Modelos de dados e contratos de API para o OCR Service."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

CONTRACT_VERSION: Literal["1.0"] = "1.0"


class OcrOptions(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: Literal["1.0"] = CONTRACT_VERSION
    request_id: str = Field(min_length=1, max_length=128)
    filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=127)
    language: str = Field(default="por", min_length=2, max_length=64)
    produce_archive: bool = True


class BinaryArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mime_type: Literal["application/pdf"]
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    content_base64: str = Field(min_length=1)


class OcrPageMetadata(BaseModel):
    page: int = Field(ge=1)
    source: Literal["ocr", "text_layer"]
    mean_confidence: float | None = Field(default=None, ge=0, le=100)
    word_count: int = Field(ge=0)


class OcrMetadata(BaseModel):
    engine: str = Field(min_length=1, max_length=64)
    engine_version: str | None = Field(default=None, max_length=64)
    languages: list[str] = Field(default_factory=list, max_length=16)
    mean_confidence: float | None = Field(default=None, ge=0, le=100)
    processing_ms: int | None = Field(default=None, ge=0)
    pages: list[OcrPageMetadata] = Field(default_factory=list, max_length=1000)


class OcrResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = CONTRACT_VERSION
    request_id: str = Field(min_length=1, max_length=128)
    status: Literal["succeeded"]
    text: str
    page_count: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Pages read: PDF pages, or the frames of a multi-frame TIFF (1 for any other image)."
        ),
    )
    input_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    archive: BinaryArtifact | None = None
    warnings: list[str] = Field(default_factory=list, max_length=50)
    metadata: OcrMetadata | None = None


class ProblemDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    retryable: bool


class ErrorEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = CONTRACT_VERSION
    request_id: str
    error: ProblemDetail


class EngineHealth(BaseModel):
    model_config = ConfigDict(extra="forbid")

    available: bool
    version: str | None = None
    languages: list[str] = Field(default_factory=list)
    error: str | None = None


class HealthResponse(BaseModel):
    """Body of both health endpoints.

    ``service`` and ``engine`` only exist on the real service; the OCR Mock
    answers just ``status`` and ``contract_version``, so both are optional.
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "degraded"]
    contract_version: Literal["1.0"] = CONTRACT_VERSION
    service: str | None = None
    engine: EngineHealth | None = None
