"""Rate limiting of the process endpoints: window behaviour, keys, 429 shape."""

from __future__ import annotations

import dataclasses
import json
import logging
import os
from collections.abc import Iterator
from typing import Any

import pytest

os.environ["OCR_SERVICE_TOKEN"] = "test-ocr-token"

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.types import ASGIApp
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send

from ocr_service import main
from ocr_service import ratelimit
from ocr_service.auth import audit_logger
from ocr_service.config import Settings
from ocr_service.ratelimit import FixedWindowLimiter
from ocr_service.ratelimit import IPRateLimitMiddleware
from ocr_service.ratelimit import RateLimitConfig
from ocr_service.ratelimit import TokenRateLimitMiddleware
from ocr_service.ratelimit import token_key
from ocr_service.schemas import ErrorEnvelope

PROCESS = "/api/v1/ocr/process"
SECRET = "test-ocr-token"


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def config(**changes: Any) -> RateLimitConfig:
    base = RateLimitConfig(enabled=True, window_seconds=60, token_requests=3, ip_requests=3)
    return dataclasses.replace(base, **changes)


# -- the window ------------------------------------------------------------------------


def test_allows_the_limit_then_refuses_with_the_seconds_left() -> None:
    clock = Clock(1000.0)  # 1000 // 60 = 16, the window ends at 1020
    window = FixedWindowLimiter(clock)

    decisions = [window.hit("k", 3, 60) for _ in range(4)]

    assert [d.allowed for d in decisions] == [True, True, True, False]
    assert [d.remaining for d in decisions] == [2, 1, 0, 0]
    assert decisions[3].retry_after == 20  # 1020 - 1000
    assert decisions[3].limit == 3


def test_retry_after_is_at_least_one_second_and_rounds_up() -> None:
    clock = Clock(1019.2)
    window = FixedWindowLimiter(clock)
    window.hit("k", 1, 60)

    assert window.hit("k", 1, 60).retry_after == 1  # 0.8 s left -> 1, never 0


def test_a_new_window_starts_from_zero() -> None:
    clock = Clock(1000.0)
    window = FixedWindowLimiter(clock)
    for _ in range(3):
        window.hit("k", 3, 60)
    assert not window.hit("k", 3, 60).allowed

    clock.now = 1020.0  # the next window

    assert window.hit("k", 3, 60).allowed


def test_keys_are_counted_independently() -> None:
    window = FixedWindowLimiter(Clock())
    for _ in range(3):
        window.hit("a", 3, 60)

    assert not window.hit("a", 3, 60).allowed
    assert window.hit("b", 3, 60).allowed


def test_the_table_is_bounded_against_key_floods(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ratelimit, "MAX_TRACKED_KEYS", 50)
    window = FixedWindowLimiter(Clock())

    for number in range(500):
        window.hit(f"spoofed-{number}", 1, 60)

    assert window.tracked_keys <= 50


def test_token_key_does_not_reveal_the_secret() -> None:
    assert SECRET not in token_key(SECRET)
    assert token_key(SECRET) == token_key(SECRET)
    assert token_key(SECRET) != token_key(SECRET + "x")


def test_settings_defaults_and_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "OCR_RATE_LIMIT_ENABLED",
        "OCR_RATE_LIMIT_WINDOW_SECONDS",
        "OCR_RATE_LIMIT_TOKEN_REQUESTS",
        "OCR_RATE_LIMIT_IP_REQUESTS",
    ):
        monkeypatch.delenv(name, raising=False)
    defaults = Settings.from_env()
    assert (
        defaults.rate_limit_enabled,
        defaults.rate_limit_window_seconds,
        defaults.rate_limit_token_requests,
        defaults.rate_limit_ip_requests,
    ) == (True, 60, 120, 240)

    monkeypatch.setenv("OCR_RATE_LIMIT_ENABLED", "false")
    monkeypatch.setenv("OCR_RATE_LIMIT_TOKEN_REQUESTS", "7")
    tuned = Settings.from_env()
    assert (tuned.rate_limit_enabled, tuned.rate_limit_token_requests) == (False, 7)

    monkeypatch.setenv("OCR_RATE_LIMIT_IP_REQUESTS", "0")
    with pytest.raises(ValueError, match="OCR_RATE_LIMIT_IP_REQUESTS"):
        Settings.from_env()
    monkeypatch.setenv("OCR_RATE_LIMIT_IP_REQUESTS", "5")
    monkeypatch.setenv("OCR_RATE_LIMIT_ENABLED", "maybe")
    with pytest.raises(ValueError, match="OCR_RATE_LIMIT_ENABLED"):
        Settings.from_env()


# -- the middlewares, in isolation -----------------------------------------------------


class Reads:
    """Records whether the application behind the limiter was reached and read."""

    def __init__(self) -> None:
        self.calls = 0
        self.body_reads = 0


def isolated(
    *,
    ip: RateLimitConfig | None = None,
    token: RateLimitConfig | None = None,
    window: FixedWindowLimiter | None = None,
) -> tuple[TestClient, Reads]:
    reads = Reads()
    inner = FastAPI()

    @inner.post("/api/v1/ocr/process")
    async def process() -> dict[str, bool]:
        return {"ok": True}

    @inner.post("/v1/ocr")
    async def process_v1() -> dict[str, bool]:
        return {"ok": True}

    @inner.get("/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    class Probe:
        def __init__(self, app: ASGIApp) -> None:
            self.app = app

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            reads.calls += 1

            async def counting() -> Any:
                reads.body_reads += 1
                return await receive()

            await self.app(scope, counting, send)

    app: ASGIApp = Probe(inner)
    if token is not None:
        app = TokenRateLimitMiddleware(app, token, window)
    if ip is not None:
        app = IPRateLimitMiddleware(app, ip, window)
    return TestClient(app), reads


def post(client: TestClient, path: str = PROCESS, **headers: str):
    return client.post(path, headers=headers)


def test_ip_budget_refuses_the_request_after_the_limit_without_reading_it() -> None:
    client, reads = isolated(ip=config(), window=FixedWindowLimiter(Clock()))

    statuses = [post(client).status_code for _ in range(5)]

    assert statuses == [200, 200, 200, 429, 429]
    assert reads.calls == 3  # the refused ones never reached the application


def test_the_429_is_problem_json_with_retry_after_and_ratelimit_headers() -> None:
    clock = Clock(1000.0)
    client, _ = isolated(ip=config(ip_requests=1), window=FixedWindowLimiter(clock))
    post(client)

    response = post(client, **{"X-Request-ID": "req-429"})

    assert response.status_code == 429
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.headers["retry-after"] == "20"
    assert response.headers["ratelimit-limit"] == "1"
    assert response.headers["ratelimit-remaining"] == "0"
    assert response.headers["ratelimit-reset"] == "20"
    assert response.headers["connection"] == "close"
    error = ErrorEnvelope.model_validate(response.json())
    assert (error.request_id, error.error.code, error.error.retryable) == (
        "req-429",
        "rate_limited",
        True,
    )


def test_the_window_rolling_over_lets_requests_in_again() -> None:
    clock = Clock(1000.0)
    client, _ = isolated(ip=config(ip_requests=2), window=FixedWindowLimiter(clock))
    assert [post(client).status_code for _ in range(3)] == [200, 200, 429]

    clock.now = 1019.0
    assert post(client).status_code == 429  # still the same window
    clock.now = 1020.0
    assert post(client).status_code == 200  # the next one


@pytest.mark.parametrize("path", ["/api/v1/ocr/process", "/v1/ocr"])
def test_both_process_paths_share_one_budget(path: str) -> None:
    client, _ = isolated(ip=config(ip_requests=2), window=FixedWindowLimiter(Clock()))

    assert post(client, "/api/v1/ocr/process").status_code == 200
    assert post(client, "/v1/ocr").status_code == 200
    assert post(client, path).status_code == 429


def test_health_and_get_requests_are_neither_counted_nor_limited() -> None:
    client, _ = isolated(ip=config(ip_requests=1), window=FixedWindowLimiter(Clock()))

    assert [client.get("/health").status_code for _ in range(20)] == [200] * 20
    assert post(client).status_code == 200  # the budget was untouched by the probes
    assert post(client).status_code == 429
    assert client.get("/health").status_code == 200  # still fine while POSTs are refused


def test_disabled_limiter_lets_everything_through() -> None:
    client, _ = isolated(
        ip=config(enabled=False, ip_requests=1), window=FixedWindowLimiter(Clock())
    )

    assert [post(client).status_code for _ in range(10)] == [200] * 10


def test_token_budget_is_per_token() -> None:
    client, _ = isolated(token=config(token_requests=2), window=FixedWindowLimiter(Clock()))

    as_a = {"Authorization": "Bearer secret-a"}
    as_b = {"Authorization": "Bearer secret-b"}
    assert [post(client, **as_a).status_code for _ in range(3)] == [200, 200, 429]
    assert post(client, **as_b).status_code == 200  # another credential, its own budget


def test_requests_without_a_bearer_value_are_not_counted_by_the_token_budget() -> None:
    window = FixedWindowLimiter(Clock())
    client, _ = isolated(token=config(token_requests=1), window=window)

    assert [post(client).status_code for _ in range(5)] == [200] * 5
    assert window.tracked_keys == 0


# -- the real application -----------------------------------------------------------------


def _layer(kind: type) -> Any:
    TestClient(main.app).get("/health")  # makes sure the middleware stack is built
    layer: Any = main.app.middleware_stack
    while not isinstance(layer, kind):
        layer = layer.app
    return layer


@pytest.fixture
def tune(monkeypatch: pytest.MonkeyPatch):
    """Lowers the limits of the running app (it was built with very high ones)."""

    def apply(*, token: int = 100000, ip: int = 100000, clock: Clock | None = None) -> None:
        for kind in (IPRateLimitMiddleware, TokenRateLimitMiddleware):
            monkeypatch.setattr(
                _layer(kind),
                "config",
                dataclasses.replace(_layer(kind).config, token_requests=token, ip_requests=ip),
            )
        if clock is not None:
            monkeypatch.setattr(ratelimit.limiter, "clock", clock)

    return apply


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


@pytest.fixture
def audit() -> Iterator[_Capture]:
    handler = _Capture()
    handler.setFormatter(main.logger.handlers[0].formatter)
    audit_logger.addHandler(handler)
    yield handler
    audit_logger.removeHandler(handler)


def real_post(token: str | None = SECRET, request_id: str = "req-rl"):
    headers = {"X-Request-ID": request_id}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return TestClient(main.app).post(
        PROCESS,
        headers=headers,
        files={"file": ("sample.png", b"x", "image/png"), "options": (None, "{}")},
    )


def test_real_app_refuses_a_token_that_exceeds_its_budget(tune, audit: _Capture) -> None:
    tune(token=2)

    statuses = [real_post().status_code for _ in range(4)]

    # 400 = past rate limit and authentication (no contract header), refused by the contract.
    assert statuses == [400, 400, 429, 429]
    events = [json.loads(line) for line in audit.lines]
    assert [e["event"] for e in events] == ["audit.rate_limited"] * 2
    event = events[0]
    assert (event["outcome"], event["subject"], event["http_status"]) == (
        "rate_limited",
        "token",
        429,
    )
    assert event["request_id"] == "req-rl"
    assert event["client_ip"] == "testclient"
    assert event["limit"] == 2 and event["window_seconds"] == 60
    assert event["token_fp"] and len(event["token_fp"]) == 12
    assert SECRET not in "\n".join(audit.lines)  # never the secret


def test_real_app_ip_budget_counts_anonymous_floods_before_authentication(tune) -> None:
    tune(ip=2)

    statuses = [real_post(token="wrong").status_code for _ in range(4)]

    assert statuses == [401, 401, 429, 429]


def test_unauthenticated_requests_do_not_spend_the_token_budget(tune) -> None:
    tune(token=1)

    assert [real_post(token="wrong").status_code for _ in range(5)] == [401] * 5
    assert real_post().status_code == 400  # the real token's single request is still there
    assert real_post().status_code == 429


def test_real_app_window_rollover(tune) -> None:
    clock = Clock(1000.0)
    tune(token=1, clock=clock)
    assert [real_post().status_code for _ in range(2)] == [400, 429]

    clock.now = 1020.0

    assert real_post().status_code == 400


def test_health_and_docs_are_unaffected_by_a_flood(tune) -> None:
    tune(token=1, ip=1)
    client = TestClient(main.app)
    assert real_post().status_code == 400
    assert real_post().status_code == 429

    for path in ("/health", "/api/v1/ocr/health", "/docs", "/openapi.json"):
        assert [client.get(path).status_code for _ in range(5)] == [200] * 5, path


def test_a_refused_upload_is_not_read(tune) -> None:
    tune(ip=1)
    real_post()  # spends the budget

    response = TestClient(main.app).post(
        PROCESS,
        headers={"Authorization": f"Bearer {SECRET}"},
        files={"file": ("big.png", b"\x00" * (4 * 1024 * 1024), "image/png")},
        data={"options": "{}"},
    )

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"
