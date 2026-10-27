"""Logging estruturado em JSON para o OCR Service."""

from __future__ import annotations

import datetime
import json
import logging
import sys
from typing import Any

REQUIRED_LOG_FIELDS = (
    "trace_id",
    "document_type",
    "latency_ms",
    "http_status",
    "error_code",
)

_RESERVED_ATTRS = frozenset(
    vars(logging.LogRecord("", 0, "", 0, "", None, None)),
) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.datetime.fromtimestamp(
                record.created,
                tz=datetime.timezone.utc,
            ).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": "ocr-service",
            "logger": record.name,
            "event": record.getMessage(),
        }
        for field in REQUIRED_LOG_FIELDS:
            payload[field] = getattr(record, field, None)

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
    return logger
