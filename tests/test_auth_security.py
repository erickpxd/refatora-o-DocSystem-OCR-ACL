"""Authentication hardening: RFC 6750 challenge, dual-accept secrets, audit trail."""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

os.environ["OCR_SERVICE_TOKEN"] = "test-ocr-token"

from fastapi.testclient import TestClient

from ocr_service import main
from ocr_service.auth import AuthMiddleware
from ocr_service.auth import audit_logger
from ocr_service.auth import token_fingerprint
from ocr_service.config import Settings
from ocr_service.schemas import ErrorEnvelope

CLIENT = TestClient(main.app)
PROCESS = "/api/v1/ocr/process"
SECRET = "test-ocr-token"


def _middleware() -> AuthMiddleware:
    CLIENT.get("/health")  # makes sure the middleware stack is built
    layer: Any = main.app.middleware_stack
    while not isinstance(layer, AuthMiddleware):
        layer = layer.app
    return layer


@pytest.fixture
def tokens(monkeypatch: pytest.MonkeyPatch):
    """Sets OCR_SERVICE_TOKEN's value as the running middleware sees it."""

    def set_tokens(value: str) -> None:
        layer = _middleware()
        monkeypatch.setattr(
            layer, "_settings", dataclasses.replace(layer._settings, api_token=value)
        )

    return set_tokens


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)
        self.lines.append(self.format(record))


@pytest.fixture
def audit() -> Iterator[_Capture]:
    """Everything the audit logger writes, formatted like the real log lines."""
    handler = _Capture()
    handler.setFormatter(main.logger.handlers[0].formatter)
    audit_logger.addHandler(handler)
    yield handler
    audit_logger.removeHandler(handler)


def _events(audit: _Capture) -> list[dict[str, Any]]:
    return [json.loads(line) for line in audit.lines]


def _post(headers: dict[str, str] | None = None):
    return CLIENT.post(
        PROCESS,
        headers=headers or {},
        files={"file": ("sample.png", b"x", "image/png"), "options": (None, "{}")},
    )


# -- the 401 challenge ----------------------------------------------------------------


def test_missing_token_is_401_with_a_bare_bearer_challenge(audit: _Capture) -> None:
    response = _post({"X-Request-ID": "req-missing"})

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer realm="ocr-service"'
    assert response.headers["content-type"].startswith("application/problem+json")
    error = ErrorEnvelope.model_validate(response.json())
    assert (error.request_id, error.error.code, error.error.retryable) == (
        "req-missing",
        "unauthorized",
        False,
    )


def test_other_authentication_scheme_is_treated_as_missing() -> None:
    response = _post({"Authorization": "Basic dXNlcjpwYXNz"})

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer realm="ocr-service"'


def test_wrong_token_is_401_with_invalid_token_challenge() -> None:
    response = _post({"Authorization": "Bearer not-the-token"})

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == (
        'Bearer realm="ocr-service", error="invalid_token"'
    )
    assert "not-the-token" not in response.text
    assert SECRET not in response.text


def test_scheme_name_is_case_insensitive_and_a_good_token_passes() -> None:
    # No contract header: the request gets past authentication and is then
    # refused by the contract check (400), which proves the 401 did not fire.
    response = _post({"Authorization": f"bearer {SECRET}"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsupported_contract_version"
    assert "www-authenticate" not in response.headers


# -- fail closed: 503 ----------------------------------------------------------------


@pytest.mark.parametrize("value", ["", "  ", ",", " , ,"])
def test_unconfigured_token_is_503_without_a_challenge(tokens, value: str) -> None:
    tokens(value)

    response = _post({"Authorization": f"Bearer {SECRET}", "X-Request-ID": "req-503"})

    assert response.status_code == 503
    assert "www-authenticate" not in response.headers
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["error"]["code"] == "service_misconfigured"
    assert response.json()["request_id"] == "req-503"


# -- rotation: every listed secret is accepted -----------------------------------------


def test_dual_accept_window_accepts_old_and_new_and_nothing_else(tokens) -> None:
    tokens("old-secret, new-secret")

    for accepted in ("old-secret", "new-secret"):
        response = _post({"Authorization": f"Bearer {accepted}"})
        assert response.status_code == 400, accepted  # past auth, refused by the contract
    refused = _post({"Authorization": "Bearer older-secret"})
    assert refused.status_code == 401

    tokens("new-secret")  # the window is closed: the old secret is dropped
    assert _post({"Authorization": "Bearer old-secret"}).status_code == 401
    assert _post({"Authorization": "Bearer new-secret"}).status_code == 400


def test_settings_parse_the_token_list() -> None:
    assert Settings(api_token="a").api_tokens == ("a",)
    assert Settings(api_token=" a , b ,,c ").api_tokens == ("a", "b", "c")
    assert Settings(api_token="").api_tokens == ()


# -- open paths -----------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/health", "/api/v1/ocr/health", "/docs", "/openapi.json"])
def test_open_paths_need_no_credential_and_leave_no_audit_event(path: str, audit: _Capture) -> None:
    assert CLIENT.get(path).status_code == 200
    assert audit.lines == []


# -- the audit trail --------------------------------------------------------------------


def test_missing_token_is_audited(audit: _Capture) -> None:
    _post({"X-Request-ID": "req-audit-1"})

    [event] = _events(audit)
    assert event["event"] == "audit.auth_denied"
    assert event["level"] == "WARNING"
    assert event["outcome"] == "missing_token"
    assert event["http_status"] == 401
    assert event["error_code"] == "unauthorized"
    assert event["request_id"] == event["trace_id"] == "req-audit-1"
    assert event["client_ip"] == "testclient"
    assert (event["method"], event["path"]) == ("POST", PROCESS)
    assert event["token_fp"] is None
    assert event["timestamp"].endswith("+00:00")


def test_wrong_token_is_audited_with_a_fingerprint_and_never_the_token(audit: _Capture) -> None:
    presented = "presented-wrong-secret-value"

    _post({"Authorization": f"Bearer {presented}", "X-Request-ID": "req-audit-2"})

    [event] = _events(audit)
    assert event["outcome"] == "invalid_token"
    assert event["token_fp"] == token_fingerprint(presented)
    assert len(event["token_fp"]) == 12
    everything = "\n".join(audit.lines)
    assert presented not in everything
    assert SECRET not in everything
    assert "authorization" not in everything.lower()


def test_misconfiguration_is_audited_as_an_error(tokens, audit: _Capture) -> None:
    tokens("")

    _post({"Authorization": f"Bearer {SECRET}", "X-Request-ID": "req-audit-3"})

    [event] = _events(audit)
    assert event["level"] == "ERROR"
    assert event["outcome"] == "service_misconfigured"
    assert event["http_status"] == 503
    assert event["request_id"] == "req-audit-3"
    # Not even a fingerprint: nothing about the credential matters here.
    assert event["token_fp"] is None
    assert SECRET not in "\n".join(audit.lines)


def test_accepted_requests_are_not_audited_as_denials(audit: _Capture) -> None:
    _post({"Authorization": f"Bearer {SECRET}"})

    assert audit.lines == []


def test_an_oversized_request_id_is_replaced_in_the_event_and_the_answer(audit: _Capture) -> None:
    response = _post({"X-Request-ID": "r" * 500})

    minted = response.headers["x-request-id"]
    assert uuid.UUID(minted)
    assert response.json()["request_id"] == minted
    assert _events(audit)[0]["request_id"] == minted


def test_a_missing_request_id_is_minted_not_logged_as_unknown(audit: _Capture) -> None:
    response = _post()

    event_id = _events(audit)[0]["request_id"]
    assert event_id != "unknown"
    assert event_id == response.headers["x-request-id"] == response.json()["request_id"]


def test_audit_survives_a_restrictive_log_level(audit: _Capture) -> None:
    main.logger.setLevel(logging.CRITICAL)
    try:
        _post({"X-Request-ID": "req-quiet"})
    finally:
        main.logger.setLevel(logging.INFO)

    assert len(_events(audit)) == 1


def test_fingerprint_is_stable_and_not_the_secret() -> None:
    assert token_fingerprint("abc") == token_fingerprint("abc")
    assert token_fingerprint("abc") != token_fingerprint("abd")
    assert token_fingerprint(None) is None
    assert "abc" not in (token_fingerprint("abc") or "")
