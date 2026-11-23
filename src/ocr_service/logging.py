"""Logging estruturado em JSON para o OCR Service."""

from __future__ import annotations

import datetime
import json
import logging
import sys
from typing import Any

from opentelemetry import trace

REQUIRED_LOG_FIELDS = (
    "trace_id",
    "document_type",
    "latency_ms",
    "http_status",
    "error_code",
)

_RESERVED_ATTRS = frozenset(
    vars(logging.LogRecord("", 0, "", 0, "", None, None)),
) | {"message", "asctime", "color_message"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.datetime.fromtimestamp(
                record.created,
                tz=datetime.UTC,
            ).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": "ocr-service",
            "logger": record.name,
            "event": record.getMessage(),
        }
        for field in REQUIRED_LOG_FIELDS:
            payload[field] = getattr(record, field, None)

        span_context = trace.get_current_span().get_span_context()
        if span_context.is_valid:
            payload["otel_trace_id"] = trace.format_trace_id(span_context.trace_id)
            payload["otel_span_id"] = trace.format_span_id(span_context.span_id)

        for k, v in record.__dict__.items():
            if k not in _RESERVED_ATTRS and not k.startswith("_") and k not in payload:
                payload[k] = v

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


def setup_logging(level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger("ocr_service")
    logger.setLevel(level.upper())
    logger.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.propagate = False

    # uvicorn configures its own plain-text loggers before it imports the app;
    # take them over so server lifecycle and error lines are JSON too.
    for name in ("uvicorn", "uvicorn.error"):
        server_logger = logging.getLogger(name)
        server_logger.handlers.clear()
        server_logger.addHandler(handler)
        server_logger.setLevel(level.upper())
        server_logger.propagate = False

    # The per-request trail is written by ocr_service.access (it knows the request
    # id and the credential fingerprint); uvicorn's plain-text line would duplicate it.
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.addHandler(logging.NullHandler())
    access.propagate = False
    return logger
