"""A worker stays responsive while it recognises text, and recognises as many documents as allowed.

The engine is CPU work. When it ran inside the route on the event loop, a busy worker could not
answer anything else: ``/health`` timed out under load (the container's own check allows 3 s and
a heavy scan takes longer), so a healthy, working container looked dead. The load test
(``scripts/loadtest.py``) found it; these tests pin it without needing a load, by holding the
engine in the middle of a document and talking to the same worker.

They are the suite's only async tests, run by AnyIO's pytest plugin (no pytest-asyncio).
"""

from __future__ import annotations

import dataclasses
import json
import os
import threading
import time

import anyio
import httpx
import pytest

os.environ["OCR_SERVICE_TOKEN"] = "test-ocr-token"

from documents import blank_png
from ocr_service import main
from ocr_service.engine import ProcessingResult
from ocr_service.schemas import OcrMetadata

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class SlowEngine:
    """Replaces ``engine.process``: blocks until released, and remembers how many ran at once."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.entered = threading.Semaphore(0)
        self._lock = threading.Lock()
        self.running = 0
        self.max_running = 0

    def __call__(self, **_kwargs: object) -> ProcessingResult:
        with self._lock:
            self.running += 1
            self.max_running = max(self.max_running, self.running)
        self.entered.release()
        try:
            assert self.release.wait(timeout=20), "the test never released the engine"
        finally:
            with self._lock:
                self.running -= 1
        return ProcessingResult(
            text="ok", page_count=1, archive=None, warnings=[], metadata=OcrMetadata(engine="t")
        )


@pytest.fixture
def slow(monkeypatch: pytest.MonkeyPatch) -> SlowEngine:
    engine = SlowEngine()
    monkeypatch.setattr(main.engine, "process", engine)
    monkeypatch.setattr(main.engine, "check_health", lambda: {"available": True, "languages": []})
    return engine


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://svc")


async def post(http: httpx.AsyncClient, request_id: str) -> httpx.Response:
    return await http.post(
        "/api/v1/ocr/process",
        headers={
            "Authorization": "Bearer test-ocr-token",
            "X-Contract-Version": "1.0",
            "X-Request-ID": request_id,
        },
        files={"file": ("a.png", blank_png(), "image/png")},
        data={
            "options": json.dumps(
                {
                    "schema_version": "1.0",
                    "request_id": request_id,
                    "filename": "a.png",
                    "mime_type": "image/png",
                    "language": "por",
                    "produce_archive": False,
                }
            )
        },
    )


async def wait_until_running(slow: SlowEngine, count: int = 1) -> None:
    for _ in range(count):
        assert await anyio.to_thread.run_sync(lambda: slow.entered.acquire(timeout=10))


async def test_health_answers_while_a_document_is_being_recognised(slow: SlowEngine) -> None:
    async with client() as http, anyio.create_task_group() as tasks:
        results: list[httpx.Response] = []

        async def ocr() -> None:
            results.append(await post(http, "req-busy"))

        tasks.start_soon(ocr)
        await wait_until_running(slow)  # the engine is now inside the document

        started = time.perf_counter()
        with anyio.fail_after(5):  # a blocked event loop would never get here
            health = await http.get("/api/v1/ocr/health")
            refused = await http.post("/api/v1/ocr/process", headers={})  # no credential
            metrics = await http.get("/metrics", headers={"Authorization": "Bearer test-ocr-token"})
        assert time.perf_counter() - started < 2

        assert health.status_code == 200 and health.json()["status"] == "ok"
        assert refused.status_code == 401  # refusals do not wait for the document either
        assert metrics.status_code == 200
        assert not results  # and the document is still being read

        slow.release.set()
    assert results[0].status_code == 200 and results[0].json()["request_id"] == "req-busy"


async def test_one_document_at_a_time_per_worker_by_default(slow: SlowEngine) -> None:
    assert main.settings.worker_concurrency == 1
    async with client() as http, anyio.create_task_group() as tasks:
        done: list[int] = []

        async def ocr(name: str) -> None:
            done.append((await post(http, name)).status_code)

        tasks.start_soon(ocr, "req-1")
        tasks.start_soon(ocr, "req-2")
        await wait_until_running(slow)
        await anyio.sleep(0.5)  # the second request had every chance to start
        assert slow.running == 1 and not done

        slow.release.set()
    assert done == [200, 200] and slow.max_running == 1


async def test_the_limit_is_configurable(slow: SlowEngine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "settings", dataclasses.replace(main.settings, worker_concurrency=2))
    async with client() as http, anyio.create_task_group() as tasks:
        done: list[int] = []

        async def ocr(name: str) -> None:
            done.append((await post(http, name)).status_code)

        for name in ("a", "b", "c"):
            tasks.start_soon(ocr, f"req-{name}")
        await wait_until_running(slow, 2)
        await anyio.sleep(0.3)
        assert slow.running == 2  # two at once, the third waits for a slot

        slow.release.set()
    assert done == [200, 200, 200] and slow.max_running == 2


async def test_a_failed_document_gives_its_slot_back(
    slow: SlowEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"n": 0}

    def flaky(**kwargs: object) -> ProcessingResult:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("tesseract died")
        return slow(**kwargs)

    monkeypatch.setattr(main.engine, "process", flaky)
    slow.release.set()
    async with client() as http:
        first = await post(http, "req-fail")
        second = await post(http, "req-after")  # would hang if the slot had leaked

    assert first.status_code == 500 and second.status_code == 200
