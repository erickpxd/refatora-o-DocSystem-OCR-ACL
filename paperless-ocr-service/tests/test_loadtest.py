"""The load driver's own logic: what counts as a failure, and what a profile sends."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import loadtest  # noqa: E402


def scenario(name: str = "steady", failed: int = 0, p95: float | None = 1.0) -> dict[str, Any]:
    return {
        "name": name,
        "failed": failed,
        "problems": {"500 boom": failed} if failed else {},
        "latency": {"p95": p95} if p95 is not None else {},
    }


def healthy(**over: Any) -> dict[str, Any]:
    report: dict[str, Any] = {
        "scenarios": [scenario()],
        "health": {"overload": {"probes": 10, "failed": 0, "latency": {"max": 0.05}}},
        "metrics_check": {"sent": 5, "counted": 5, "consistent": True},
        "after": {"health_status": 200},
    }
    report.update(over)
    return report


def test_a_clean_run_has_no_failures() -> None:
    assert loadtest.evaluate(healthy(), max_p95=None, max_probe_s=3) == []


def test_an_unexpected_answer_fails_the_run() -> None:
    reasons = loadtest.evaluate(healthy(scenarios=[scenario(failed=2)]), None, 3)

    assert len(reasons) == 1 and "2 unexpected" in reasons[0] and "500 boom" in reasons[0]


def test_the_p95_cap_applies_only_when_given() -> None:
    slow = healthy(scenarios=[scenario(p95=30.0)])

    assert loadtest.evaluate(slow, None, 3) == []
    assert "p95 30.0s above 20s" in loadtest.evaluate(slow, 20.0, 3)[0]


def test_an_unanswered_health_probe_fails_the_run() -> None:
    report = healthy(health={"heavy": {"probes": 6, "failed": 5, "latency": {"max": 2.7}}})

    assert "unanswered 5/6 times during heavy" in loadtest.evaluate(report, None, 3)[0]


def test_a_slow_health_probe_fails_even_when_it_answered() -> None:
    report = healthy(health={"heavy": {"probes": 6, "failed": 0, "latency": {"max": 3.4}}})

    assert "took 3.4s during heavy" in loadtest.evaluate(report, None, 3)[0]


def test_lost_requests_fail_the_run() -> None:
    report = healthy(metrics_check={"sent": 80, "counted": 77, "consistent": False})

    assert "counted 77 requests, 80 were sent" in loadtest.evaluate(report, None, 3)[0]


def test_a_service_that_is_unhealthy_afterwards_fails_the_run() -> None:
    assert (
        "unhealthy after the load"
        in loadtest.evaluate(healthy(after={"health_status": 0}), None, 3)[0]
    )


def refusal(**over: Any) -> dict[str, Any]:
    shape = {"status": 429, "code": "rate_limited", "retry_after": "42", "problem_json": True}
    shape.update(over)
    return shape


@pytest.mark.parametrize("accepted", [10, 15, 20])
def test_the_rate_limit_accepts_between_one_and_all_workers_budgets(accepted: int) -> None:
    limit = {"accepted": accepted, "budget": 10, "workers": 2, "refusal": refusal()}

    assert loadtest.evaluate(healthy(ratelimit=limit), None, 3) == []


@pytest.mark.parametrize("accepted", [3, 21])
def test_a_rate_limit_outside_that_range_fails(accepted: int) -> None:
    limit = {"accepted": accepted, "budget": 10, "workers": 2, "refusal": refusal()}

    assert "accepted" in loadtest.evaluate(healthy(ratelimit=limit), None, 3)[0]


@pytest.mark.parametrize(
    "broken",
    [{"status": 500}, {"code": "other"}, {"retry_after": None}, {"problem_json": False}],
)
def test_a_malformed_refusal_fails_the_run(broken: dict[str, Any]) -> None:
    limit = {"accepted": 10, "budget": 10, "workers": 2, "refusal": refusal(**broken)}

    assert "malformed" in loadtest.evaluate(healthy(ratelimit=limit), None, 3)[0]


def test_a_scenario_counts_statuses_and_separates_expected_from_unexpected() -> None:
    results = iter(
        [
            (200, 0.1, None),
            (200, 0.3, None),
            (413, 0.0, None),
            (500, 0.2, None),
            (0, 5.0, "ReadTimeout: slow"),
            (200, 0.2, "empty text"),
        ]
    )
    jobs = [lambda: next(results) for _ in range(6)]

    result = loadtest.run_scenario("mixed", jobs, clients=1, expected={200, 413})

    assert result["requests"] == 6 and result["ok"] == 3 and result["failed"] == 3
    assert result["statuses"] == {0: 1, 200: 3, 413: 1, 500: 1}
    assert result["problems"] == {"500": 1, "0 ReadTimeout: slow": 1, "200 empty text": 1}
    assert result["latency"]["n"] == 3  # only the good answers are timed


class Stub:
    """A driver stand-in: profile_steps only builds closures, it never calls them."""


def names(profile: str) -> list[str]:
    docs = {
        n: loadtest.Doc(n, b"x", "image/png")
        for n in (
            "tiny.png",
            "heavy.pdf",
            "scan.pdf",
            "clean-por.png",
            "columns.png",
            "pages.tiff",
            "native.pdf",
        )
    }
    return [step["name"] for step in loadtest.profile_steps(profile, docs, Stub())]  # type: ignore[arg-type]


def test_profiles_have_the_scenarios_they_promise() -> None:
    assert len(names("smoke")) == 5 and any("heavy" in n for n in names("smoke"))
    assert any("hostile" in n for n in names("smoke"))
    assert names("ratelimit") == ["rate limit under concurrency"]


def test_the_full_profile_sends_three_times_the_smoke_requests() -> None:
    docs = {
        n: loadtest.Doc(n, b"x", "image/png")
        for n in (
            "tiny.png",
            "heavy.pdf",
            "scan.pdf",
            "clean-por.png",
            "columns.png",
            "pages.tiff",
            "native.pdf",
        )
    }

    def total(profile: str) -> int:
        return sum(len(s["jobs"]) for s in loadtest.profile_steps(profile, docs, Stub()))  # type: ignore[arg-type]

    assert total("full") > 2 * total("smoke")


def test_liveness_is_probed_during_the_heavy_scenarios_only() -> None:
    docs = {
        n: loadtest.Doc(n, b"x", "image/png")
        for n in (
            "tiny.png",
            "heavy.pdf",
            "scan.pdf",
            "clean-por.png",
            "columns.png",
            "pages.tiff",
            "native.pdf",
        )
    }
    probed = {s["name"]: s["probe"] for s in loadtest.profile_steps("smoke", docs, Stub())}  # type: ignore[arg-type]

    assert probed["steady: 4 clients, tiny image"] is False
    assert probed["heavy: 3-page A4 scans, 6 clients"] is True


def test_the_markdown_states_the_verdict_and_the_reasons() -> None:
    report = healthy(profile="smoke", failures=["health unanswered 5/6"])
    report["scenarios"] = [
        {
            "name": "steady",
            "clients": 4,
            "requests": 12,
            "ok": 12,
            "failed": 0,
            "latency": {"p50": 0.3, "p95": 0.5, "max": 0.6},
            "requests_per_s": 9.0,
        }
    ]
    report["health"] = {}

    text = loadtest.markdown(report)

    assert "**Verdict: FAIL**" in text and "- health unanswered 5/6" in text
    assert "| steady | 4 | 12 | 12 | 0 |" in text
