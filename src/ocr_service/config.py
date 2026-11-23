"""Configurações do OCR Service via variáveis de ambiente (12-Factor App)."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MiB
DEFAULT_MAX_PAGES = 50


def _as_int(value: str | None, default: int) -> int:
    if not value or not value.strip():
        return default
    return int(value.strip())


@dataclass(frozen=True, slots=True)
class Settings:
    api_token: str
    host: str = "0.0.0.0"
    port: int = 8001
    default_language: str = "por"
    available_languages: str = "por,eng"
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES
    max_pages: int = DEFAULT_MAX_PAGES
    tesseract_timeout_seconds: int = 30
    log_level: str = "INFO"

    @property
    def api_tokens(self) -> tuple[str, ...]:
        """Accepted secrets: ``OCR_SERVICE_TOKEN`` may list several, comma-separated.

        A secret must not contain a comma or whitespace (``openssl rand -hex 32``
        is safe). Several values are the dual-accept window of a rotation.
        """
        return tuple(
            token for token in (part.strip() for part in self.api_token.split(",")) if token
        )

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            api_token=os.getenv("OCR_SERVICE_TOKEN", ""),
            host=os.getenv("OCR_SERVICE_HOST", "0.0.0.0"),
            port=_as_int(os.getenv("OCR_SERVICE_PORT"), 8001),
            default_language=os.getenv("OCR_SERVICE_DEFAULT_LANGUAGE", "por"),
            available_languages=os.getenv("OCR_SERVICE_AVAILABLE_LANGUAGES", "por,eng"),
            max_upload_bytes=_as_int(
                os.getenv("OCR_SERVICE_MAX_UPLOAD_BYTES"), DEFAULT_MAX_UPLOAD_BYTES
            ),
            max_pages=_as_int(os.getenv("OCR_SERVICE_MAX_PAGES"), DEFAULT_MAX_PAGES),
            tesseract_timeout_seconds=_as_int(os.getenv("OCR_SERVICE_TIMEOUT_SECONDS"), 30),
            log_level=os.getenv("OCR_SERVICE_LOG_LEVEL", "INFO").upper(),
        )
