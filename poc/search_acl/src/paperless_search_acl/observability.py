"""Logs estruturados (JSON) da ACL de busca.

Espelha a ACL de OCR: logger dedicado (``paperless_search_acl.events``) com
handler próprio e ``propagate=False``, para que cada linha no contêiner seja um
objeto JSON completo, ingerível por jq/Loki/ELK sem parsing adicional.

Os campos obrigatórios seguem o contrato de observabilidade do Capstone —
``timestamp``, ``trace_id``, ``search_mode``, ``latency_ms``, ``http_status`` e
``error_code`` (``null`` quando não se aplicam). Em vez de ``document_type``
(OCR), a ACL de busca registra ``search_mode`` (query/text/title), que é o
contexto estável de cada decisão de roteamento.

Eventos emitidos:

===========================================  ==================================
``search.acl.attempt_succeeded``             Tentativa HTTP bem-sucedida.
``search.acl.attempt_failed``                Tentativa falha (com ``will_retry``).
``search.routing.request_routed``            Consulta respondida pelo serviço.
``search.routing.fallback_triggered``        Queda para o índice legado
                                             (``reason``: ``service_error`` ou
                                             ``empty_result``).
``search.routing.legacy``                    Pass-through legado (DEBUG).
``search.routing.config_error``              Configuração inválida (ERROR).
===========================================  ==================================
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import sys
import threading
from typing import Any
from typing import Final

EVENT_LOGGER_NAME: Final = "paperless_search_acl.events"
SERVICE_NAME: Final = "paperless-search-acl"
REQUIRED_FIELDS: Final = (
    "trace_id",
    "search_mode",
    "latency_ms",
    "http_status",
    "error_code",
)

# Atributos nativos do LogRecord: não devem ser copiados no payload.
_RESERVED_ATTRIBUTES: Final = frozenset(
    vars(logging.LogRecord("", 0, "", 0, "", None, None)),
) | {"message", "asctime"}

_setup_lock = threading.Lock()


class JsonFormatter(logging.Formatter):
    """Serializa ``LogRecord`` em uma linha JSON com campos padronizados."""

    def __init__(self, service: str) -> None:
        super().__init__()
        self._service = service

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.datetime.fromtimestamp(
                record.created,
                tz=datetime.UTC,
            ).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self._service,
            "logger": record.name,
            "event": record.getMessage(),
        }
        payload.update(dict.fromkeys(REQUIRED_FIELDS))
        for key, value in record.__dict__.items():
            if key not in _RESERVED_ATTRIBUTES and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


class _LiveStderrHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """StreamHandler que sempre resolve ``sys.stderr`` no momento da escrita.

    Evita reter um descritor antigo depois que o processo (ou o pytest) troca
    ``sys.stderr`` depois da configuração do logger.
    """

    def __init__(self) -> None:
        super().__init__(sys.stderr)

    @property
    def stream(self) -> Any:
        return sys.stderr

    @stream.setter
    def stream(self, _value: Any) -> None:
        """Ignora atribuições: o destino é sempre o stderr corrente."""


def get_event_logger() -> logging.Logger:
    """Retorna o logger de eventos JSON, configurando-o uma única vez."""
    logger = logging.getLogger(EVENT_LOGGER_NAME)
    if getattr(logger, "_search_acl_configured", False):
        return logger
    with _setup_lock:
        if not getattr(logger, "_search_acl_configured", False):
            handler = _LiveStderrHandler()
            handler.setFormatter(JsonFormatter(SERVICE_NAME))
            logger.addHandler(handler)
            logger.setLevel(os.getenv("SEARCH_ACL_LOG_LEVEL", "INFO").upper())
            logger.propagate = False
            logger._search_acl_configured = True  # type: ignore[attr-defined]
    return logger


def log_event(level: int, event: str, **fields: Any) -> None:
    """Emite um evento estruturado.

    Args:
        level: nível ``logging`` (ex.: ``logging.WARNING``).
        event: nome estável do evento (ex.: ``search.routing.fallback_triggered``).
        **fields: campos adicionais; os obrigatórios ausentes saem ``null``.
    """
    get_event_logger().log(level, event, extra=fields)
