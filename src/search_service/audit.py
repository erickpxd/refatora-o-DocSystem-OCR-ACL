"""Structured audit log: who changed the index, and who was refused.

One JSON line per audited request on the ``search_service.audit`` logger, so it
can be shipped and searched as evidence for a migration or an incident.

What is recorded (and nothing else)
-----------------------------------
``ts`` (UTC, ms), ``request_id``, ``category`` (``mutation``, ``read``,
``auth``), ``action``, ``outcome``, ``status``, ``latency_ms``, ``client_ip``,
``token_fp``, ``authenticated``, ``document_ids`` (+ ``document_count`` and
``document_ids_truncated``) and a small ``detail`` object of counts and codes.

Redaction policy
----------------
* Secrets: the bearer value is never stored. ``token_fp`` is the first 12 hex
  characters of its SHA-256, which identifies a credential without revealing it
  (a wrong token yields the fingerprint of the wrong value).
* Content: no title, content, tag, correspondent or other document field is ever
  logged, and neither is the text of a query (only its length and term count).
  Bulk failure reasons are reduced to counts because validation messages can echo
  input.
* Document ids are identifiers, not content: each is cut to 128 characters and at
  most ``SEARCH_AUDIT_MAX_DOCUMENT_IDS`` are listed per event, with the total in
  ``document_count``.
* Reads: failures and denials are always recorded; successful reads (``query``,
  ``reconcile``) are recorded as request-level summaries with probability
  ``SEARCH_AUDIT_READ_SAMPLE_RATE`` (default 0, off).
* The audit trail must never break a request: an error while emitting is logged
  and swallowed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import sys
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime
from typing import Any

from starlette.types import ASGIApp
from starlette.types import Message
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send

from search_service.config import Settings

logger = logging.getLogger("search_service.audit")
internal_logger = logging.getLogger(__name__)

AUDITED_PREFIX = "/api/v1/search/"
REQUEST_ID_HEADER = "X-Request-ID"
MAX_ID_CHARS = 128
_REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,64}")
_DELETE_PREFIX = "/api/v1/search/index/"

# action -> category
CATEGORIES = {
    "index": "mutation",
    "bulk_index": "mutation",
    "change_event": "mutation",
    "delete": "mutation",
    "reconcile": "read",
    "query": "read",
}

# Replaced in tests to make sampling deterministic.
sampler = random.random


@dataclass
class AuditContext:
    request_id: str
    document_ids: list[str] = field(default_factory=list)
    document_count: int | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    authenticated: bool = False


current: ContextVar[AuditContext | None] = ContextVar("audit_context", default=None)


def request_id() -> str | None:
    context = current.get()
    return context.request_id if context else None


def note(
    document_ids: list[str] | None = None,
    *,
    document_count: int | None = None,
    authenticated: bool | None = None,
    **detail: Any,
) -> None:
    """Adds facts about the current request, from inside a route or dependency."""
    context = current.get()
    if context is None:
        return
    if document_ids is not None:
        context.document_ids = [str(item)[:MAX_ID_CHARS] for item in document_ids]
    if document_count is not None:
        context.document_count = document_count
    if authenticated is not None:
        context.authenticated = authenticated
    context.detail.update(detail)


def token_fingerprint(authorization: str | None) -> str | None:
    """Short non-reversible fingerprint of the bearer value, or None."""
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not value:
        return None
    return hashlib.sha256(value.encode()).hexdigest()[:12]


def action_for(method: str, path: str) -> str:
    if path == "/api/v1/search/index/bulk" and method == "POST":
        return "bulk_index"
    if path == "/api/v1/search/index" and method == "POST":
        return "index"
    if path == "/api/v1/search/events" and method == "POST":
        return "change_event"
    if path == "/api/v1/search/query" and method == "GET":
        return "query"
    if path == "/api/v1/search/reconcile" and method == "GET":
        return "reconcile"
    if (
        method == "DELETE"
        and path.startswith(_DELETE_PREFIX)
        and "/" not in path[len(_DELETE_PREFIX) :]
    ):
        return "delete"
    return "unknown"


def outcome_for(status: int) -> str:
    if 200 <= status < 300:
        return "success"
    return {
        401: "auth_failed",
        403: "auth_failed",
        404: "not_found",
        429: "rate_limited",
        503: "unavailable",
    }.get(status, "rejected" if status < 500 else "error")


def _resolve_request_id(headers: dict[bytes, bytes]) -> str:
    supplied = headers.get(b"x-request-id", b"").decode("latin-1")
    if _REQUEST_ID.fullmatch(supplied):
        return supplied
    return uuid.uuid4().hex


class AuditMiddleware:
    """Assigns a request id and writes one audit event per search API request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope["headers"])
        context = AuditContext(request_id=_resolve_request_id(headers))
        token = current.set(context)
        started = time.monotonic()
        status = 500
        path = scope["path"]
        audited = path.startswith(AUDITED_PREFIX)
        action = action_for(scope["method"], path) if audited else ""
        if action == "delete":
            context.document_ids = [path[len(_DELETE_PREFIX) :][:MAX_ID_CHARS]]

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", [])
                message["headers"] = [
                    *message["headers"],
                    (REQUEST_ID_HEADER.lower().encode(), context.request_id.encode()),
                ]
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            current.reset(token)
            if audited:
                self._emit(scope, headers, context, action, status, started)

    @staticmethod
    def _emit(
        scope: Scope,
        headers: dict[bytes, bytes],
        context: AuditContext,
        action: str,
        status: int,
        started: float,
    ) -> None:
        try:
            settings = Settings.from_env()
            if not settings.audit_enabled:
                return
            category = CATEGORIES.get(action, "other")
            outcome = outcome_for(status)
            if outcome == "auth_failed":
                category = "auth"
            if (
                category == "read"
                and outcome == "success"
                and sampler() >= settings.audit_read_sample_rate
            ):
                return
            ids = context.document_ids[: settings.audit_max_document_ids]
            count = (
                context.document_count
                if context.document_count is not None
                else len(context.document_ids)
            )
            client = scope.get("client")
            event: dict[str, Any] = {
                "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
                "event": "audit",
                "request_id": context.request_id,
                "category": category,
                "action": action,
                "outcome": outcome,
                "status": status,
                "latency_ms": round((time.monotonic() - started) * 1000, 2),
                "client_ip": str(client[0]) if client else None,
                "token_fp": token_fingerprint(
                    headers.get(b"authorization", b"").decode("latin-1")
                ),
                "authenticated": context.authenticated,
                "document_ids": ids,
                "document_count": count,
                "document_ids_truncated": len(context.document_ids) > len(ids),
                "detail": context.detail,
            }
            if outcome in {"success", "not_found"} or category == "read":
                level = logging.INFO
            else:
                level = logging.WARNING
            logger.log(level, json.dumps(event, ensure_ascii=True, default=str))
        except Exception:  # an audit failure must never fail the request
            internal_logger.exception("could not write the audit event")


def configure_logging() -> None:
    """Makes the audit lines visible: uvicorn only configures its own loggers."""
    if not any(getattr(h, "_audit", False) for h in logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        handler._audit = True  # type: ignore[attr-defined]
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
