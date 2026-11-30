"""The request body cap: oversized uploads are cut off while they stream in.

The streaming tests run a real uvicorn server on a loopback port, because the
in-process test client hands the application the whole body at once and could
not show an early abort.
"""

from __future__ import annotations

import os
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
import pytest

os.environ["OCR_SERVICE_TOKEN"] = "test-ocr-token"

import uvicorn
from fastapi import FastAPI
from fastapi import File
from fastapi import Form
from fastapi import UploadFile
from fastapi.testclient import TestClient
from starlette.types import ASGIApp
from starlette.types import Message
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send

from ocr_service import limits
from ocr_service import main
from ocr_service.limits import BodyLimitMiddleware
from ocr_service.schemas import ErrorEnvelope

LIMIT = 1000  # file bytes allowed by the small test app


class Probe:
    """What the application behind the limiter actually saw."""

    def __init__(self) -> None:
        self.requests = 0
        self.bytes_delivered = 0


class CountingApp:
    """Sits behind the limiter and counts the body bytes delivered to the app."""

    def __init__(self, app: ASGIApp, probe: Probe) -> None:
        self.app = app
        self.probe = probe

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.probe.requests += 1

        async def counting() -> Message:
            message = await receive()
            if message["type"] == "http.request":
                self.probe.bytes_delivered += len(message.get("body", b""))
            return message

        await self.app(scope, counting, send)


def small_app(probe: Probe, monkeypatch: pytest.MonkeyPatch) -> ASGIApp:
    monkeypatch.setattr(limits, "MULTIPART_OVERHEAD_BYTES", 0)
    inner = FastAPI()

    @inner.post("/upload")
    async def upload(file: UploadFile = File(...), options: str = Form(...)) -> dict[str, int]:
        return {"size": len(await file.read())}

    return BodyLimitMiddleware(CountingApp(inner, probe), max_upload_bytes=LIMIT)


@contextmanager
def serve(app: ASGIApp) -> Iterator[str]:
    with socket.socket() as probe_socket:
        probe_socket.bind(("127.0.0.1", 0))
        port = probe_socket.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", lifespan="off")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("test server did not start")
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


MULTIPART_HEAD = (
    b"--b\r\n"
    b'Content-Disposition: form-data; name="file"; filename="a.bin"\r\n'
    b"Content-Type: application/octet-stream\r\n\r\n"
)


def stream(total: int, chunk: int, sent: list[int]) -> Iterator[bytes]:
    """A chunked (no Content-Length) multipart body of ``total`` bytes.

    It opens a valid multipart part and then keeps sending file bytes, without
    ever closing it, so the parser is happy to read until it is cut off.
    """
    head = MULTIPART_HEAD[:total]
    sent[0] += len(head)
    yield head
    remaining = total - len(head)
    while remaining > 0:
        piece = min(chunk, remaining)
        remaining -= piece
        sent[0] += piece
        yield b"x" * piece


# -- Content-Length known up front ---------------------------------------------------


def test_declared_oversize_is_413_without_the_app_seeing_the_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe = Probe()
    client = TestClient(small_app(probe, monkeypatch))

    response = client.post(
        "/upload",
        headers={"X-Request-ID": "req-413"},
        files={"file": ("a.bin", b"x" * (LIMIT + 1), "application/octet-stream")},
        data={"options": "{}"},
    )

    assert response.status_code == 413
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.headers["connection"] == "close"
    error = ErrorEnvelope.model_validate(response.json())
    assert (error.request_id, error.error.code, error.error.retryable) == (
        "req-413",
        "payload_too_large",
        False,
    )
    assert probe.requests == 0


def test_a_body_within_the_cap_goes_through(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = Probe()
    client = TestClient(small_app(probe, monkeypatch))

    response = client.post(
        "/upload",
        files={"file": ("a.bin", b"x" * 100, "application/octet-stream")},
        data={"options": "{}"},
    )

    assert response.status_code == 200
    assert response.json() == {"size": 100}


def test_methods_without_a_body_are_not_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = Probe()
    app = small_app(probe, monkeypatch)

    assert TestClient(app).get("/upload").status_code == 405  # the route's own answer
    assert probe.requests == 1


# -- streaming: no Content-Length ----------------------------------------------------


def test_streamed_oversize_is_aborted_early_and_answered_413(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe = Probe()
    with serve(small_app(probe, monkeypatch)) as base:
        sent = [0]
        started = time.monotonic()
        response = httpx.post(
            f"{base}/upload",
            headers={"Content-Type": "multipart/form-data; boundary=b"},
            content=stream(100 * LIMIT, 500, sent),
        )
        elapsed = time.monotonic() - started

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"
    assert elapsed < 5
    # The server stopped reading at the cap: the application never saw the rest.
    assert probe.bytes_delivered <= LIMIT + 4096


def test_streaming_exactly_the_cap_is_not_rejected_by_the_limiter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe = Probe()
    with serve(small_app(probe, monkeypatch)) as base:
        sent = [0]
        response = httpx.post(
            f"{base}/upload",
            headers={"Content-Type": "multipart/form-data; boundary=b"},
            content=stream(LIMIT, 100, sent),
        )

    # Not a 413: the (unparseable) body reached the application, which refused it
    # for its own reasons.
    assert response.status_code != 413
    assert probe.bytes_delivered == LIMIT


# -- the real application ----------------------------------------------------------------


def test_real_app_aborts_a_streamed_upload_above_the_limit() -> None:
    limit = main.settings.max_upload_bytes
    total = limit + limits.MULTIPART_OVERHEAD_BYTES + 8 * 1024 * 1024  # well past the cap
    probe = Probe()
    with serve(CountingApp(main.app, probe)) as base:
        sent = [0]
        started = time.monotonic()
        response = httpx.post(
            f"{base}/api/v1/ocr/process",
            headers={
                "Authorization": "Bearer test-ocr-token",
                "X-Contract-Version": "1.0",
                "X-Request-ID": "req-stream",
                "Content-Type": "multipart/form-data; boundary=b",
            },
            content=stream(total, 64 * 1024, sent),
            timeout=30,
        )
        elapsed = time.monotonic() - started

    assert response.status_code == 413
    assert response.headers["content-type"].startswith("application/problem+json")
    error = ErrorEnvelope.model_validate(response.json())
    assert (error.request_id, error.error.code) == ("req-stream", "payload_too_large")
    assert elapsed < 10
    # What the *server* handed to the application stopped at the cap (plus the
    # chunk that crossed it). The client's own count proves nothing: on a fast
    # runner loopback buffers can swallow the whole body before the server reacts.
    cap = limit + limits.MULTIPART_OVERHEAD_BYTES
    assert probe.bytes_delivered > cap
    assert probe.bytes_delivered <= cap + 1024 * 1024
    assert probe.bytes_delivered < total - 4 * 1024 * 1024


def test_real_app_declared_oversize_is_413_before_any_parsing() -> None:
    limit = main.settings.max_upload_bytes
    payload = b"\x00" * (limit + limits.MULTIPART_OVERHEAD_BYTES + 1)
    started = time.monotonic()

    response = TestClient(main.app).post(
        "/api/v1/ocr/process",
        headers={
            "Authorization": "Bearer test-ocr-token",
            "X-Contract-Version": "1.0",
            "X-Request-ID": "req-declared",
        },
        files={"file": ("big.png", payload, "image/png")},
        data={"options": "{}"},
    )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"
    assert time.monotonic() - started < 5


def test_authentication_comes_before_the_cap() -> None:
    payload = b"\x00" * (main.settings.max_upload_bytes + limits.MULTIPART_OVERHEAD_BYTES + 1)

    response = TestClient(main.app).post(
        "/api/v1/ocr/process",
        files={"file": ("big.png", payload, "image/png")},
        data={"options": "{}"},
    )

    assert response.status_code == 401  # an anonymous caller learns nothing about limits


def test_file_part_slightly_over_the_limit_still_gets_the_exact_413() -> None:
    limit = main.settings.max_upload_bytes
    response = TestClient(main.app).post(
        "/api/v1/ocr/process",
        headers={
            "Authorization": "Bearer test-ocr-token",
            "X-Contract-Version": "1.0",
            "X-Request-ID": "req-exact",
        },
        files={
            "file": ("big.png", b"\x00" * (limit + 1), "image/png"),
            "options": (
                None,
                '{"schema_version":"1.0","request_id":"req-exact","filename":"big.png",'
                '"mime_type":"image/png","language":"por","produce_archive":false}',
            ),
        },
    )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"
    assert str(limit) in response.json()["error"]["message"]
