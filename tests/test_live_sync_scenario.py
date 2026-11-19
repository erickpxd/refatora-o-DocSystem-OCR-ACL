"""Runs the fake-monolith live sync scenario in-process and over real HTTP."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from live_sync_scenario import FakeMonolith
from live_sync_scenario import Transport
from live_sync_scenario import run_scenario
from live_sync_scenario import urllib_transport
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app

TOKEN = "test-search-token"


@pytest.fixture(autouse=True)
def fresh_index(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_SERVICE_TOKEN", TOKEN)
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))


def in_process_transport(client: TestClient) -> Transport:
    def send(
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        response = client.request(
            method,
            path,
            json=body,
            params=params,
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        return response.status_code, response.json() if response.content else None

    return send


@pytest.fixture
def live_server() -> Iterator[str]:
    """The real app on a real socket, served by uvicorn in a thread."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


def test_scenario_passes_in_process() -> None:
    lines: list[str] = []

    run_scenario(FakeMonolith(in_process_transport(TestClient(app))), log=lines.append)

    assert lines[-1] == "scenario passed"
    assert len(lines) > 10


def test_scenario_passes_over_a_real_http_socket(live_server: str) -> None:
    monolith = FakeMonolith(urllib_transport(live_server, TOKEN))

    run_scenario(monolith, log=lambda _line: None)


def test_scenario_can_be_repeated_against_the_same_index(live_server: str) -> None:
    for _ in range(2):
        run_scenario(
            FakeMonolith(urllib_transport(live_server, TOKEN)), log=lambda _line: None
        )


def test_scenario_fails_loudly_when_the_service_misbehaves() -> None:
    """If the service ignored versions, the scenario must notice."""
    client = TestClient(app)
    real = in_process_transport(client)

    def always_applied(
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        status, payload = real(method, path, body, params)
        if path.endswith("/events") and status == 200:
            payload = {**payload, "result": "applied", "reason": None}
        return status, payload

    with pytest.raises(AssertionError):
        run_scenario(FakeMonolith(always_applied), log=lambda _line: None)


def test_the_reconcile_cursor_scopes_a_run_to_its_own_prefix(live_server: str) -> None:
    first = FakeMonolith(urllib_transport(live_server, TOKEN))
    second = FakeMonolith(urllib_transport(live_server, TOKEN))
    first.create("one", "conteudo")
    second.create("one", "conteudo")

    assert set(first.known()) == {first.doc_id("one")}
    assert set(second.known()) == {second.doc_id("one")}
