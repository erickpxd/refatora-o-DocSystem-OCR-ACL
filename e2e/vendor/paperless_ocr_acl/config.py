"""Configuração da ACL obtida exclusivamente de variáveis de ambiente.

Variáveis suportadas (12-Factor):

=================================  ==========================================
``OCR_ACL_ENABLED``                Feature flag. ``false`` preserva o parser
                                   Tesseract legado sem nenhuma chamada HTTP.
``OCR_ACL_ENDPOINT``               URL do serviço OCR (mock ou ocr-service).
``OCR_SERVICE_TOKEN``              Bearer token compartilhado com o serviço.
``OCR_ACL_TIMEOUT_SECONDS``        Timeout de leitura/escrita por tentativa.
``OCR_ACL_CONNECT_TIMEOUT_SECONDS`` Timeout de conexão por tentativa.
``OCR_ACL_MAX_RESPONSE_BYTES``     Limite do corpo de resposta aceito.
``OCR_ACL_MAX_ATTEMPTS``           Tentativas para falhas transitórias (3).
``OCR_ACL_RETRY_BACKOFF_SECONDS``  Base do backoff exponencial (0.5 s).
``OCR_ACL_FALLBACK_ENABLED``       Fallback automático para o Tesseract do
                                   monólito quando o serviço falha (true).
=================================  ==========================================
"""

from __future__ import annotations

import os
from dataclasses import dataclass

MAX_ATTEMPTS_CEILING = 10


class AclConfigurationError(ValueError):
    """Indica configuração ausente ou inválida da integração."""


def _as_bool(value: str | None, *, default: bool = False) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def read_fallback_flag() -> bool:
    """Lê apenas a flag de fallback.

    Usada pelo parser quando a configuração completa é inválida: mesmo nesse
    caso o upload deve seguir pelo parser legado, se o fallback estiver ativo.
    """
    return _as_bool(os.getenv("OCR_ACL_FALLBACK_ENABLED"), default=True)


@dataclass(frozen=True, slots=True)
class AclSettings:
    """Configuração imutável da ACL, validada na construção."""

    enabled: bool
    endpoint: str
    token: str
    timeout_seconds: float
    connect_timeout_seconds: float
    max_response_bytes: int
    max_attempts: int = 3
    retry_backoff_seconds: float = 0.5
    fallback_enabled: bool = True

    @classmethod
    def from_env(cls, *, require_credentials: bool = True) -> AclSettings:
        """Constrói a configuração a partir do ambiente.

        Args:
            require_credentials: quando ``True`` e a ACL estiver ativa, exige
                endpoint e token. ``score()`` usa ``False`` para decidir a
                seleção do parser sem falhar por falta de segredo.

        Raises:
            AclConfigurationError: valores ausentes, não numéricos ou fora
                dos limites aceitos.
        """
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
            max_attempts = int(os.getenv("OCR_ACL_MAX_ATTEMPTS", "3"))
            retry_backoff_seconds = float(
                os.getenv("OCR_ACL_RETRY_BACKOFF_SECONDS", "0.5"),
            )
        except ValueError as exc:
            raise AclConfigurationError(
                "Timeouts, tentativas e limites da ACL devem ser numéricos.",
            ) from exc

        if timeout_seconds <= 0 or connect_timeout_seconds <= 0:
            raise AclConfigurationError("Timeouts da ACL devem ser positivos.")
        if max_response_bytes <= 0:
            raise AclConfigurationError(
                "OCR_ACL_MAX_RESPONSE_BYTES deve ser positivo.",
            )
        if not 1 <= max_attempts <= MAX_ATTEMPTS_CEILING:
            raise AclConfigurationError(
                f"OCR_ACL_MAX_ATTEMPTS deve estar entre 1 e {MAX_ATTEMPTS_CEILING}.",
            )
        if retry_backoff_seconds < 0:
            raise AclConfigurationError(
                "OCR_ACL_RETRY_BACKOFF_SECONDS não pode ser negativo.",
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
            max_attempts=max_attempts,
            retry_backoff_seconds=retry_backoff_seconds,
            fallback_enabled=read_fallback_flag(),
        )
