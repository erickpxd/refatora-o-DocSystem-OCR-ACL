"""Logs estruturados (JSON) da ACL de OCR.

Os eventos são emitidos em um logger dedicado (``paperless_ocr_acl.events``)
com handler próprio e ``propagate=False``. Assim, cada linha nos logs do
contêiner é um objeto JSON completo, sem o prefixo textual do formatter do
Paperless-ngx, e pode ser ingerida diretamente por Loki/ELK/jq.

Todo evento contém, no mínimo, os campos exigidos pelo contrato de
observabilidade do Capstone: ``timestamp``, ``trace_id``, ``document_type``,
``latency_ms``, ``http_status`` e ``error_code`` (``null`` quando não se
aplicam).
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import sys
import threading
from typing import Any, Final

EVENT_LOGGER_NAME: Final = "paperless_ocr_acl.events"
SERVICE_NAME: Final = "paperless-ocr-acl"
REQUIRED_FIELDS: Final = (
    "trace_id",
    "document_type",
    "latency_ms",
    "http_status",
    "error_code",
)

# Atributos nativos do LogRecord: não devem ser copiados para o payload.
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

    Evita reter um descritor antigo quando o processo (ou o pytest) troca
    ``sys.stderr`` depois da configuração do logger.
    """

    def __init__(self) -> None:
        super().__init__(sys.stderr)

    @property  # type: ignore[override]
    def stream(self) -> Any:
        return sys.stderr

    @stream.setter
    def stream(self, _value: Any) -> None:
        """Ignora atribuições: o destino é sempre o stderr corrente."""


def get_event_logger() -> logging.Logger:
    """Retorna o logger de eventos JSON, configurando-o uma única vez."""
    logger = logging.getLogger(EVENT_LOGGER_NAME)
    if getattr(logger, "_ocr_acl_configured", False):
        return logger
    with _setup_lock:
        if not getattr(logger, "_ocr_acl_configured", False):
            handler = _LiveStderrHandler()
            handler.setFormatter(JsonFormatter(SERVICE_NAME))
            logger.addHandler(handler)
            logger.setLevel(os.getenv("OCR_ACL_LOG_LEVEL", "INFO").upper())
            logger.propagate = False
            logger._ocr_acl_configured = True  # type: ignore[attr-defined]
    return logger


def log_event(level: int, event: str, **fields: Any) -> None:
    """Emite um evento estruturado.

    Args:
        level: nível ``logging`` (ex.: ``logging.ERROR``).
        event: nome estável do evento (ex.: ``acl.ocr.fallback_triggered``).
        **fields: campos adicionais; os obrigatórios ausentes saem ``null``.
    """
    try:
        from celery import current_task
    except ImportError:  # Unit tests and standalone ACL callers.
        current_task = None
    if current_task and current_task.request.id:
        fields.setdefault("task_id", current_task.request.id)
    get_event_logger().log(level, event, extra=fields)
