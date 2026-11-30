"""Rate limiting: window behaviour, identities, configuration and secret hygiene."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from search_service import rate_limit
from search_service.config import DEFAULT_RATE_LIMIT_IP_REQUESTS
from search_service.config import DEFAULT_RATE_LIMIT_TOKEN_REQUESTS
from search_service.config import DEFAULT_RATE_LIMIT_WINDOW_SECONDS
from search_service.config import Settings
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app
from search_service.rate_limit import FixedWindowLimiter

QUERY = "/api/v1/search/query"
INDEX = "/api/v1/search/index"
READ = "read-secret-0123456789"
WRITE = "write-secret-0123456789"


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


# -- the limiter itself ----------------------------------------------------------------


def test_requests_up_to_the_limit_are_allowed_then_refused() -> None:
    limiter = FixedWindowLimiter(Clock())

    decisions = [limiter.hit("k", 3, 60) for _ in range(5)]

    assert [d.allowed for d in decisions] == [True, True, True, False, False]
    assert [d.remaining for d in decisions] == [2, 1, 0, 0, 0]
    assert all(d.limit == 3 for d in decisions)


def test_the_window_rolls_over_and_the_budget_comes_back() -> None:
    clock = Clock(1000.0)  # window index 16 of 60s: [960, 1020)
    limiter = FixedWindowLimiter(clock)
    for _ in range(3):
        limiter.hit("k", 3, 60)
    assert not limiter.hit("k", 3, 60).allowed

    clock.now = 1019.9
    assert not limiter.hit("k", 3, 60).allowed
    clock.now = 1020.0

    assert limiter.hit("k", 3, 60).allowed


def test_retry_after_is_the_time_left_in_the_window() -> None:
    clock = Clock(1000.0)  # 20 s left of [960, 1020)
    limiter = FixedWindowLimiter(clock)
    limiter.hit("k", 1, 60)

    assert limiter.hit("k", 1, 60).retry_after == 20
    clock.now = 1019.2
    assert limiter.hit("k", 1, 60).retry_after == 1  # never 0
    clock.now = 1020.0
    assert limiter.hit("k", 1, 60).allowed


def test_waiting_retry_after_always_succeeds() -> None:
    clock = Clock(1003.4)
    limiter = FixedWindowLimiter(clock)
    limiter.hit("k", 1, 60)
    refused = limiter.hit("k", 1, 60)

    clock.now += refused.retry_after

    assert limiter.hit("k", 1, 60).allowed


def test_refused_requests_do_not_consume_budget() -> None:
    limiter = FixedWindowLimiter(Clock())
    for _ in range(50):
        limiter.hit("k", 2, 60)

    assert limiter._windows["k"][1] == 2


def test_keys_have_independent_budgets() -> None:
    limiter = FixedWindowLimiter(Clock())
    limiter.hit("a", 1, 60)

    assert not limiter.hit("a", 1, 60).allowed
    assert limiter.hit("b", 1, 60).allowed


def test_a_burst_across_a_boundary_is_at_most_twice_the_limit() -> None:
    clock = Clock(1019.0)
    limiter = FixedWindowLimiter(clock)
    before = sum(limiter.hit("k", 5, 60).allowed for _ in range(10))
    clock.now = 1020.0
    after = sum(limiter.hit("k", 5, 60).allowed for _ in range(10))

    assert (before, after) == (5, 5)


def test_the_number_of_tracked_keys_is_bounded(monkeypatch) -> None:
    monkeypatch.setattr(rate_limit, "MAX_TRACKED_KEYS", 50)
    limiter = FixedWindowLimiter(Clock())

    for number in range(500):
        limiter.hit(f"spoofed-{number}", 10, 60)

    assert limiter.tracked_keys <= 50


def test_expired_windows_are_dropped_before_live_ones(monkeypatch) -> None:
    monkeypatch.setattr(rate_limit, "MAX_TRACKED_KEYS", 5)
    clock = Clock(1000.0)
    limiter = FixedWindowLimiter(clock)
    for number in range(5):
        limiter.hit(f"old-{number}", 10, 60)
    clock.now = 1100.0
    limiter.hit("live", 10, 60)

    assert limiter.tracked_keys == 1


# -- configuration ---------------------------------------------------------------------


def test_defaults_suit_local_load_tests(monkeypatch) -> None:
    for name in (
        "SEARCH_RATE_LIMIT_ENABLED",
        "SEARCH_RATE_LIMIT_WINDOW_SECONDS",
        "SEARCH_RATE_LIMIT_TOKEN_REQUESTS",
        "SEARCH_RATE_LIMIT_IP_REQUESTS",
    ):
        monkeypatch.delenv(name, raising=False)

    settings = Settings.from_env()

    assert settings.rate_limit_enabled is True
    assert settings.rate_limit_window_seconds == DEFAULT_RATE_LIMIT_WINDOW_SECONDS == 60
    assert settings.rate_limit_token_requests == DEFAULT_RATE_LIMIT_TOKEN_REQUESTS
    assert settings.rate_limit_ip_requests == DEFAULT_RATE_LIMIT_IP_REQUESTS
    assert (settings.rate_limit_token_requests, settings.rate_limit_ip_requests) == (
        3000,
        6000,
    )
    # The per-address budget is the looser one: the monolith shares one address.
    assert settings.rate_limit_ip_requests > settings.rate_limit_token_requests


def test_rate_limits_come_from_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_ENABLED", "false")
    monkeypatch.setenv("SEARCH_RATE_LIMIT_WINDOW_SECONDS", "10")
    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "7")
    monkeypatch.setenv("SEARCH_RATE_LIMIT_IP_REQUESTS", "9")

    settings = Settings.from_env()

    assert settings.rate_limit_enabled is False
    assert settings.rate_limit_window_seconds == 10
    assert settings.rate_limit_token_requests == 7
    assert settings.rate_limit_ip_requests == 9


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_enabled_accepts_the_usual_truthy_spellings(monkeypatch, value) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_ENABLED", value)

    assert Settings.from_env().rate_limit_enabled is True


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SEARCH_RATE_LIMIT_ENABLED", "maybe"),
        ("SEARCH_RATE_LIMIT_WINDOW_SECONDS", "0"),
        ("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "-5"),
        ("SEARCH_RATE_LIMIT_IP_REQUESTS", "many"),
    ],
)
def test_invalid_settings_fail_loudly(monkeypatch, name, value) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        Settings.from_env()


# -- through the API -----------------------------------------------------------


@pytest.fixture
def clock(monkeypatch) -> Clock:
    clock = Clock(1000.0)
    monkeypatch.setattr(rate_limit.limiter, "clock", clock)
    return clock


@pytest.fixture
def client(tmp_path, monkeypatch, clock) -> TestClient:
    for name in (
        "SEARCH_SERVICE_TOKEN",
        "SEARCH_RATE_LIMIT_ENABLED",
        "SEARCH_RATE_LIMIT_WINDOW_SECONDS",
        "SEARCH_RATE_LIMIT_TOKEN_REQUESTS",
        "SEARCH_RATE_LIMIT_IP_REQUESTS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SEARCH_SERVICE_READ_TOKEN", READ)
    monkeypatch.setenv("SEARCH_SERVICE_WRITE_TOKEN", WRITE)
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    return TestClient(app)


def get(client: TestClient, token: str | None = READ, **params):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.get(QUERY, headers=headers, params={"q": "x", **params})


def test_the_token_budget_returns_429_with_retry_after(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "3")

    statuses = [get(client).status_code for _ in range(5)]
    refused = get(client)

    assert statuses == [200, 200, 200, 429, 429]
    assert refused.headers["retry-after"] == "20"
    assert refused.headers["ratelimit-limit"] == "3"
    assert refused.headers["ratelimit-remaining"] == "0"
    assert refused.headers["ratelimit-reset"] == "20"
    body = refused.json()
    assert body["code"] == "rate_limited"
    assert "token" in body["message"] and "3" in body["message"]


def test_the_window_behaviour_through_the_api(
    client: TestClient, monkeypatch, clock: Clock
) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "2")
    assert [get(client).status_code for _ in range(3)] == [200, 200, 429]

    clock.now = 1019.0
    assert get(client).status_code == 429
    clock.now = 1020.0

    assert [get(client).status_code for _ in range(3)] == [200, 200, 429]


def test_the_window_length_is_configurable(
    client: TestClient, monkeypatch, clock: Clock
) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "1")
    monkeypatch.setenv("SEARCH_RATE_LIMIT_WINDOW_SECONDS", "5")
    clock.now = 1000.0  # window [1000, 1005)
    assert get(client).status_code == 200

    refused = get(client)
    clock.now = 1005.0

    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "5"
    assert get(client).status_code == 200


def test_each_token_has_its_own_budget(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "2")
    for _ in range(2):
        assert get(client, READ).status_code == 200
    assert get(client, READ).status_code == 429

    other = client.post(
        INDEX,
        headers={"Authorization": f"Bearer {WRITE}"},
        json={"document_id": "d", "title": "t", "content": "c"},
    )

    assert other.status_code == 200


def test_the_limit_applies_to_writes_and_deletes_too(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "2")
    headers = {"Authorization": f"Bearer {WRITE}"}

    first = client.delete(f"{INDEX}/a", headers=headers)
    second = client.delete(f"{INDEX}/b", headers=headers)
    third = client.delete(f"{INDEX}/c", headers=headers)

    assert [first.status_code, second.status_code] == [404, 404]
    assert third.status_code == 429


def test_a_bulk_request_costs_one_request(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "2")
    headers = {"Authorization": f"Bearer {WRITE}"}
    documents = [
        {"document_id": f"d{n}", "title": "t", "content": "c"} for n in range(50)
    ]

    statuses = [
        client.post(
            "/api/v1/search/index/bulk", headers=headers, json={"documents": documents}
        ).status_code
        for _ in range(3)
    ]

    assert statuses == [200, 200, 429]  # 50 documents per call, one request each


def test_the_ip_budget_covers_every_token_and_unauthenticated_requests(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_IP_REQUESTS", "4")

    mixed = [
        get(client, READ).status_code,
        get(client, "guess-1").status_code,
        get(client, None).status_code,
        get(client, "guess-2").status_code,
    ]
    refused = get(client, READ)

    assert mixed == [200, 401, 401, 401]
    assert refused.status_code == 429
    assert "endereço" in refused.json()["message"]
    assert refused.headers["retry-after"] == "20"


def test_token_guessing_with_fresh_tokens_is_throttled(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_IP_REQUESTS", "10")

    statuses = [get(client, f"guess-{n}").status_code for n in range(15)]

    assert statuses == [401] * 10 + [429] * 5


def test_failed_authentication_does_not_spend_the_token_budget(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "1")

    for _ in range(5):
        assert get(client, "wrong").status_code == 401

    assert get(client, READ).status_code == 200


def test_a_denied_scope_does_not_spend_the_budget(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "2")

    for _ in range(5):
        assert get(client, WRITE).status_code == 403

    assert get(client, READ).status_code == 200


def test_the_ip_limit_is_applied_before_authentication_and_validation(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_IP_REQUESTS", "1")
    client.get(QUERY)  # 401, spends the address budget

    assert client.get(QUERY).status_code == 429
    assert client.post(INDEX, content=b"not json").status_code == 429


def test_health_and_docs_are_never_limited(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_IP_REQUESTS", "1")
    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "1")

    for _ in range(10):
        assert client.get("/health").status_code == 200
        assert client.get("/openapi.json").status_code == 200
        assert client.get("/docs").status_code == 200


def test_the_limiter_can_be_switched_off(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_ENABLED", "false")
    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "1")
    monkeypatch.setenv("SEARCH_RATE_LIMIT_IP_REQUESTS", "1")

    assert all(get(client).status_code == 200 for _ in range(20))
    assert rate_limit.limiter.tracked_keys == 0


def test_the_budget_is_read_per_request(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "1")
    assert get(client).status_code == 200
    assert get(client).status_code == 429

    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "5")

    assert get(client).status_code == 200


def test_the_default_budget_lets_a_load_test_through(client: TestClient) -> None:
    assert all(get(client).status_code == 200 for _ in range(300))


def test_forwarded_for_cannot_be_used_to_dodge_the_ip_limit(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_IP_REQUESTS", "2")
    statuses = [
        client.get(
            QUERY,
            headers={"X-Forwarded-For": f"10.0.0.{n}", "X-Real-IP": f"10.1.0.{n}"},
        ).status_code
        for n in range(4)
    ]

    assert statuses == [401, 401, 429, 429]


def test_a_429_never_leaks_the_token_in_logs_or_body(
    client: TestClient, monkeypatch, caplog
) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "1")
    get(client)

    with caplog.at_level(logging.DEBUG):
        refused = get(client)

    assert refused.status_code == 429
    assert "exceeded" in caplog.text
    assert READ not in caplog.text + refused.text + str(dict(refused.headers))


def test_the_token_key_is_a_digest_not_the_secret() -> None:
    key = rate_limit.token_key(READ)

    assert READ not in key
    assert key == rate_limit.token_key(READ)
    assert key != rate_limit.token_key(WRITE)
