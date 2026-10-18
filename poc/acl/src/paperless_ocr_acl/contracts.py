"""DTOs independentes usados na fronteira HTTP da ACL."""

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

