"""``scripts/e2e.py`` against the real app over a socket, plus its failure modes.

``make e2e`` runs the same driver against the Compose service; here it runs
against an in-process uvicorn so the suite notices when the driver and the
contract drift apart, without needing Docker.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app

# The script is not a package; locate it next to the tests, in the repository
# and in the test image alike.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import e2e  # noqa: E402

READ = "e2e-read-token"
WRITE = "e2e-write-token"


@pytest.fixture
def base_url(tmp_path, monkeypatch) -> Iterator[str]:
    monkeypatch.setenv("SEARCH_SERVICE_READ_TOKEN", READ)
    monkeypatch.setenv("SEARCH_SERVICE_WRITE_TOKEN", WRITE)
    monkeypatch.setenv("SEARCH_RATE_LIMIT_ENABLED", "false")
    monkeypatch.setattr(
        routes, "repo", SqliteSearchRepository(str(tmp_path / "search.db"))
    )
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


def test_every_check_passes_against_the_service(base_url: str) -> None:
    api = e2e.Api(base_url, READ, WRITE)
    report = e2e.Report()

    e2e.play(api, report)

    assert [c.name for c in report.failed] == []
    groups = {check.group for check in report.checks}
    assert groups == {
        "contract",
        "backfill",
        "query",
        "live sync",
        "rollback",
        "cleanup",
    }


def test_main_writes_the_evidence_and_exits_zero(
    base_url: str, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "e2e.py",
            "--base-url",
            base_url,
            "--read-token",
            READ,
            "--write-token",
            WRITE,
            "--evidence-dir",
            str(tmp_path / "evidence"),
        ],
    )

    assert e2e.main() == 0

    data = json.loads((tmp_path / "evidence" / "e2e-report.json").read_text())
    assert data["failed"] == 0 and data["passed"] == len(data["checks"])
    markdown = (tmp_path / "evidence" / "e2e-report.md").read_text()
    assert "**PASSED**" in markdown
    assert READ not in markdown and WRITE not in markdown
    assert READ not in json.dumps(data) and WRITE not in json.dumps(data)


def test_a_broken_contract_fails_the_run(base_url: str, tmp_path, monkeypatch) -> None:
    """Swapped scopes: reads with the write token and the reverse."""
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "e2e.py",
            "--base-url",
            base_url,
            "--read-token",
            WRITE,
            "--write-token",
            READ,
            "--evidence-dir",
            str(tmp_path / "evidence"),
        ],
    )

    assert e2e.main() == 1

    data = json.loads((tmp_path / "evidence" / "e2e-report.json").read_text())
    assert data["failed"] > 0
    assert any("detail" in check for check in data["checks"] if not check["passed"])


def test_an_unreachable_service_exits_two(tmp_path, monkeypatch) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    monkeypatch.setattr(
        sys,
        "argv",
        ["e2e.py", "--base-url", f"http://127.0.0.1:{port}", "--read-token", "a"]
        + ["--write-token", "b", "--evidence-dir", str(tmp_path)],
    )

    assert e2e.main() == 2
