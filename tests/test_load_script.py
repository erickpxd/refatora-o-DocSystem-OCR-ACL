"""The load script's own arithmetic: percentiles, error rate and thresholds."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# The script is not a package; locate it next to the tests, in the repository
# and in the test image alike.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))

from load_test import Stats  # noqa: E402
from load_test import parse_args  # noqa: E402
from load_test import violations  # noqa: E402


def stats(latencies: list[float], errors: int = 0) -> Stats:
    return Stats(latencies_ms=latencies, errors=errors, elapsed=1.0)


def test_percentiles_pick_ranked_samples() -> None:
    item = stats([float(value) for value in range(1, 101)])

    assert item.percentile(0.50) == 51.0
    assert item.percentile(0.95) == 96.0
    assert stats([]).percentile(0.95) == 0.0


def test_failed_requests_count_toward_the_error_rate() -> None:
    item = stats([1.0] * 97, errors=3)

    assert item.count == 100
    assert item.error_rate == 0.03


def args(**overrides: object) -> argparse.Namespace:
    namespace = parse_args([])
    for name, value in overrides.items():
        setattr(namespace, name, value)
    return namespace


def test_no_thresholds_means_no_violations() -> None:
    assert violations({"query": stats([5000.0], errors=1)}, args()) == []


def test_thresholds_flag_slow_or_failing_clients() -> None:
    problems = violations(
        {"query": stats([900.0] * 10), "backfill": stats([1.0] * 9, errors=1)},
        args(max_p95_ms=500.0, max_error_rate=0.05),
    )

    assert len(problems) == 2
    assert "query: p95" in problems[0]
    assert "backfill: error rate" in problems[1]


def test_a_run_without_completed_queries_fails() -> None:
    assert violations({"query": stats([])}, args()) == ["query: no request completed"]
