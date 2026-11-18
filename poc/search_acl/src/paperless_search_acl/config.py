"""Configuração da ACL de busca obtida exclusivamente de variáveis de ambiente.

Variáveis suportadas (12-Factor):

=====================================  ==========================================
``SEARCH_ACL_ENABLED``                 Feature flag. ``false`` preserva o índice
                                       Tantivy legado sem nenhuma chamada HTTP.
``SEARCH_ACL_ENDPOINT``                URL completa da consulta do Search
                                       Service (``GET`` com ``q`` e ``limit``).
``SEARCH_SERVICE_TOKEN``               Bearer token compartilhado com o serviço
                                       (o mesmo usado pelo backfill).
``SEARCH_ACL_TIMEOUT_SECONDS``         Timeout de leitura/escrita por tentativa.
``SEARCH_ACL_CONNECT_TIMEOUT_SECONDS`` Timeout de conexão por tentativa.
``SEARCH_ACL_MAX_RESPONSE_BYTES``      Limite do corpo de resposta aceito.
``SEARCH_ACL_MAX_ATTEMPTS``            Tentativas para falhas transitórias (3).
``SEARCH_ACL_RETRY_BACKOFF_SECONDS``   Base do backoff exponencial (0.5 s).
``SEARCH_ACL_MAX_RESULTS``             Limite de IDs buscados por consulta;
                                       o contrato do serviço impõe teto 100.
``SEARCH_ACL_FALLBACK_ENABLED``        Fallback automático para o índice legado
                                       quando o serviço falha (true).
``SEARCH_ACL_FALLBACK_ON_EMPTY``       Fallback quando o serviço responde sem
                                       resultados — cobre índice ainda não
                                       sincronizado e campos que o serviço não
                                       indexa (true).
=====================================  ==========================================

Configuração inválida nunca derruba a UI: o roteador trata o erro como
"desabilitado" e segue pelo índice legado (evento ``search.routing.config_error``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass

MAX_ATTEMPTS_CEILING = 10
# Teto do contrato do Search Service: ``limit`` com ``le=100`` (HTTP 422 acima).
SERVICE_MAX_LIMIT = 100
DEFAULT_ENDPOINT = "http://search-service:8002/api/v1/search/query"


class SearchAclConfigurationError(ValueError):
    """Indica configuração ausente ou inválida da ACL de busca."""


def _as_bool(value: str | None, *, default: bool = False) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def read_enabled_flag() -> bool:
    """Lê apenas a flag de habilitação, sem validar o restante da configuração.

    Usada pelo roteador antes de ``SearchAclSettings.from_env()``: com a flag
    desligada (ou env inválida) nenhuma validação pesada roda e o caminho
    legado é seguido silenciosamente.
    """
    return _as_bool(os.getenv("SEARCH_ACL_ENABLED"), default=False)


@dataclass(frozen=True, slots=True)
class SearchAclSettings:
    """Configuração imutável da ACL de busca, validada na construção."""

    enabled: bool
    endpoint: str
    token: str
    timeout_seconds: float
    connect_timeout_seconds: float
    max_response_bytes: int
    max_attempts: int = 3
    retry_backoff_seconds: float = 0.5
    max_results: int = SERVICE_MAX_LIMIT
    fallback_enabled: bool = True
    fallback_on_empty: bool = True

    @classmethod
    def from_env(cls, *, require_credentials: bool = True) -> SearchAclSettings:
        """Constrói a configuração a partir do ambiente.

        Args:
            require_credentials: quando ``True`` e a ACL estiver ativa, exige
                endpoint e token.

        Raises:
            SearchAclConfigurationError: valores ausentes, não numéricos ou
                fora dos limites aceitos.
        """
        enabled = _as_bool(os.getenv("SEARCH_ACL_ENABLED"), default=False)
        endpoint = os.getenv("SEARCH_ACL_ENDPOINT", DEFAULT_ENDPOINT).strip()
        token = os.getenv("SEARCH_SERVICE_TOKEN", "").strip()

        try:
            timeout_seconds = float(os.getenv("SEARCH_ACL_TIMEOUT_SECONDS", "5"))
            connect_timeout_seconds = float(
                os.getenv("SEARCH_ACL_CONNECT_TIMEOUT_SECONDS", "2"),
            )
            max_response_bytes = int(
                os.getenv("SEARCH_ACL_MAX_RESPONSE_BYTES", "1048576"),
            )
            max_attempts = int(os.getenv("SEARCH_ACL_MAX_ATTEMPTS", "3"))
            retry_backoff_seconds = float(
                os.getenv("SEARCH_ACL_RETRY_BACKOFF_SECONDS", "0.5"),
            )
            max_results = int(os.getenv("SEARCH_ACL_MAX_RESULTS", "100"))
        except ValueError as exc:
            raise SearchAclConfigurationError(
                "Timeouts, tentativas e limites da ACL de busca devem ser numéricos.",
            ) from exc

        if timeout_seconds <= 0 or connect_timeout_seconds <= 0:
            raise SearchAclConfigurationError(
                "Timeouts da ACL de busca devem ser positivos.",
            )
        if max_response_bytes <= 0:
            raise SearchAclConfigurationError(
                "SEARCH_ACL_MAX_RESPONSE_BYTES deve ser positivo.",
            )
        if not 1 <= max_attempts <= MAX_ATTEMPTS_CEILING:
            raise SearchAclConfigurationError(
                f"SEARCH_ACL_MAX_ATTEMPTS deve estar entre 1 e {MAX_ATTEMPTS_CEILING}.",
            )
        if retry_backoff_seconds < 0:
            raise SearchAclConfigurationError(
                "SEARCH_ACL_RETRY_BACKOFF_SECONDS não pode ser negativo.",
            )
        if not 1 <= max_results <= SERVICE_MAX_LIMIT:
            raise SearchAclConfigurationError(
                f"SEARCH_ACL_MAX_RESULTS deve estar entre 1 e {SERVICE_MAX_LIMIT} "
                "(teto do contrato do Search Service).",
            )
        if require_credentials and enabled and not endpoint:
            raise SearchAclConfigurationError(
                "SEARCH_ACL_ENDPOINT não foi configurado.",
            )
        if require_credentials and enabled and not token:
            raise SearchAclConfigurationError(
                "SEARCH_SERVICE_TOKEN não foi configurado.",
            )

        return cls(
            enabled=enabled,
            endpoint=endpoint,
            token=token,
            timeout_seconds=timeout_seconds,
            connect_timeout_seconds=connect_timeout_seconds,
            max_response_bytes=max_response_bytes,
            max_attempts=max_attempts,
            retry_backoff_seconds=retry_backoff_seconds,
            max_results=max_results,
            fallback_enabled=_as_bool(
                os.getenv("SEARCH_ACL_FALLBACK_ENABLED"),
                default=True,
            ),
            fallback_on_empty=_as_bool(
                os.getenv("SEARCH_ACL_FALLBACK_ON_EMPTY"),
                default=True,
            ),
        )
