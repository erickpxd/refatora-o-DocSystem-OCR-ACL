"""DTOs independentes usados na fronteira HTTP da ACL.

Contrato ``1.0``. O campo ``metadata`` de ``OcrResult`` é uma extensão
aditiva e opcional (introduzida com o ocr-service real): o OCR Mock não o
envia e continua compatível.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

CONTRACT_VERSION = "1.0"


class OcrOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = CONTRACT_VERSION
    request_id: str = Field(min_length=1, max_length=128)
    filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=127)
    language: str = Field(default="eng", min_length=2, max_length=64)
    produce_archive: bool = True


class BinaryArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mime_type: Literal["application/pdf"]
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    content_base64: str = Field(min_length=1)


class OcrPageMetadata(BaseModel):
    """Estatísticas de uma página: origem do texto e confiança média."""

    model_config = ConfigDict(extra="forbid")

    page: int = Field(ge=1)
    source: Literal["ocr", "text_layer"]
    mean_confidence: float | None = Field(default=None, ge=0, le=100)
    word_count: int = Field(ge=0)


class OcrMetadata(BaseModel):
    """Metadados do motor de OCR e da confiança agregada do documento."""

    model_config = ConfigDict(extra="forbid")

    engine: str = Field(min_length=1, max_length=64)
    engine_version: str | None = Field(default=None, max_length=64)
    languages: list[str] = Field(default_factory=list, max_length=16)
    mean_confidence: float | None = Field(default=None, ge=0, le=100)
    processing_ms: int | None = Field(default=None, ge=0)
    pages: list[OcrPageMetadata] = Field(default_factory=list, max_length=1000)


class OcrResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"]
    request_id: str = Field(min_length=1, max_length=128)
    status: Literal["succeeded"]
    text: str
    page_count: int | None = Field(default=None, ge=1)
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
