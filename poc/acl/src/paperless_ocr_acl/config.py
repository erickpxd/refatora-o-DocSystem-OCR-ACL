"""Configuração da ACL obtida exclusivamente de variáveis de ambiente."""

from __future__ import annotations

import os
from dataclasses import dataclass


class AclConfigurationError(ValueError):
    """Indica configuração ausente ou inválida da integração."""


def _as_bool(value: str | None, *, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class AclSettings:
    enabled: bool
    endpoint: str
    token: str
    timeout_seconds: float
    connect_timeout_seconds: float
    max_response_bytes: int

    @classmethod
    def from_env(cls, *, require_credentials: bool = True) -> "AclSettings":
        enabled = _as_bool(os.getenv("OCR_ACL_ENABLED"), default=False)
        endpoint = os.getenv(
            "OCR_ACL_ENDPOINT",
            "http://ocr-mock:8001/v1/ocr",
        ).strip()
        token = os.getenv("OCR_SERVICE_TOKEN", "").strip()

        try:
            timeout_seconds = float(os.getenv("OCR_ACL_TIMEOUT_SECONDS", "10"))
            connect_timeout_seconds = float(
                os.getenv("OCR_ACL_CONNECT_TIMEOUT_SECONDS", "2"),
            )
            max_response_bytes = int(
                os.getenv("OCR_ACL_MAX_RESPONSE_BYTES", "8388608"),
            )
        except ValueError as exc:
            raise AclConfigurationError(
                "Timeouts e limite de resposta da ACL devem ser numéricos.",
            ) from exc

        if timeout_seconds <= 0 or connect_timeout_seconds <= 0:
            raise AclConfigurationError("Timeouts da ACL devem ser positivos.")
        if max_response_bytes <= 0:
            raise AclConfigurationError(
                "OCR_ACL_MAX_RESPONSE_BYTES deve ser positivo.",
            )
        if require_credentials and enabled and not endpoint:
            raise AclConfigurationError("OCR_ACL_ENDPOINT não foi configurado.")
        if require_credentials and enabled and not token:
            raise AclConfigurationError("OCR_SERVICE_TOKEN não foi configurado.")

        return cls(
            enabled=enabled,
            endpoint=endpoint,
            token=token,
            timeout_seconds=timeout_seconds,
            connect_timeout_seconds=connect_timeout_seconds,
            max_response_bytes=max_response_bytes,
        )

