"""``error_code_for`` maps any error body to a stable machine-readable code."""

from __future__ import annotations

import json

import pytest

from search_service.observability import PROBLEM_TYPE_PREFIX
from search_service.observability import error_code_for


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (422, b"{}", "validation_error"),
        (413, json.dumps({"code": "payload_too_large"}).encode(), "payload_too_large"),
        (
            401,
            json.dumps({"type": f"{PROBLEM_TYPE_PREFIX}unauthorized"}).encode(),
            "unauthorized",
        ),
        (400, json.dumps({"type": "https://elsewhere/x"}).encode(), "http_400"),
        (404, json.dumps({"code": 5}).encode(), "http_404"),
        (502, b"<html>bad gateway</html>", "http_502"),
        (500, json.dumps(["not", "a", "dict"]).encode(), "http_500"),
        (500, b"", "http_500"),
    ],
    ids=[
        "validation",
        "code",
        "problem-type",
        "foreign-type",
        "non-string-code",
        "not-json",
        "list-body",
        "empty",
    ],
)
def test_error_code_for(status: int, body: bytes, expected: str) -> None:
    assert error_code_for(status, body) == expected
