"""The repository must not block the event loop while SQLite works."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time

import pytest

from search_service.domain.models import SearchDocument
from search_service.infrastructure.repositories import SqliteSearchRepository

SLOW_SECONDS = 0.3


@pytest.fixture
def repo(tmp_path) -> SqliteSearchRepository:
    repository = SqliteSearchRepository(str(tmp_path / "search.db"))
    repository._connect = _slow_connect(repository._connect)  # type: ignore[method-assign]
    return repository


def _slow_connect(connect):
    """Every connection sleeps, standing in for a long query."""

    def slow() -> sqlite3.Connection:
        time.sleep(SLOW_SECONDS)
        return connect()

    return slow


async def _longest_stall(work) -> float:
    """The largest gap between two ticks of a 10 ms heartbeat during ``work``."""
    gaps: list[float] = []
    running = True

    async def heartbeat() -> None:
        last = time.perf_counter()
        while running:
            await asyncio.sleep(0.01)
            now = time.perf_counter()
            gaps.append(now - last)
            last = now

    task = asyncio.create_task(heartbeat())
    await asyncio.sleep(0.05)
    await work()
    running = False
    await task
    return max(gaps)


@pytest.mark.parametrize(
    "operation",
    [
        lambda repo: repo.index(
            SearchDocument(document_id="a", title="t", content="c")
        ),
        lambda repo: repo.search("termo"),
        lambda repo: repo.get("a"),
        lambda repo: repo.delete("a"),
        lambda repo: repo.list_projections(None, 10),
        lambda repo: repo.ping(),
    ],
    ids=["index", "search", "get", "delete", "list_projections", "ping"],
)
def test_slow_storage_does_not_stall_the_loop(repo, operation) -> None:
    stall = asyncio.run(_longest_stall(lambda: operation(repo)))
    assert stall < SLOW_SECONDS / 2


def test_storage_work_runs_off_the_loop_thread(repo) -> None:
    seen: list[int] = []
    connect = repo._connect

    def record() -> sqlite3.Connection:
        seen.append(threading.get_ident())
        return connect()

    repo._connect = record  # type: ignore[method-assign]

    async def run() -> int:
        await repo.ping()
        return threading.get_ident()

    loop_thread = asyncio.run(run())
    assert seen and loop_thread not in seen


def test_the_pool_is_bounded_by_the_workers_setting(tmp_path) -> None:
    repo = SqliteSearchRepository(str(tmp_path / "search.db"), workers=1)
    threads: set[int] = set()
    connect = repo._connect

    def record() -> sqlite3.Connection:
        threads.add(threading.get_ident())
        return connect()

    repo._connect = record  # type: ignore[method-assign]

    async def run() -> None:
        await asyncio.gather(*[repo.ping() for _ in range(8)])

    asyncio.run(run())
    assert len(threads) == 1


def test_the_database_uses_wal_so_queries_and_the_backfill_coexist(tmp_path) -> None:
    repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    with repo._connect() as connection:
        mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode == "wal"
