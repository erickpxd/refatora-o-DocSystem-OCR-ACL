"""The benchmark report: merging result files and the numbers it derives from them."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import bench_report  # noqa: E402


def run(latency: float, *, ok: bool = True, f1: float = 100.0, conf: float | None = 90.0) -> dict:
    result: dict[str, Any] = {"ok": ok, "latency_s": latency}
    if ok:
        result.update({"words_f1": f1, "mean_confidence": conf, "order_sim": f1})
    else:
        result["error"] = "timeout"
    return result


def doc(pages: int, runs: list[dict]) -> dict:
    return {"pages": pages, "kind": "scan", "cold": runs[0], "runs": runs}


def write(out: Path, name: str, payload: dict) -> None:
    (out / name).write_text(json.dumps(payload))


@pytest.fixture
def out(tmp_path: Path) -> Path:
    # service: a 1-page and a 4-page document, 4 runs each
    write(
        tmp_path,
        "e1-service-a4.json",
        {
            "docs": {
                "a4-one.png": doc(1, [run(1.0), run(2.0), run(3.0), run(4.0)]),
                "a4-four.pdf": doc(4, [run(8.0)] * 4),
            },
            "resources": {},
        },
    )
    # acl: the 4-page document times out every time after 10 s
    write(
        tmp_path,
        "e1-acl-a4.json",
        {
            "docs": {
                "a4-one.png": doc(1, [run(1.0)] * 4),
                "a4-four.pdf": doc(4, [run(10.0, ok=False)] * 4),
            },
        },
    )
    write(
        tmp_path, "e1-acl-a4.service-resources.json", {"cpu_seconds": 30.0, "memory_peak_mib": 400}
    )
    # the quality tier of the same run lives in its own file and is merged
    write(
        tmp_path,
        "e1-service-quality.json",
        {"docs": {"clean-eng.png": doc(1, [run(0.5, f1=90.0)] * 2)}, "resources": {}},
    )
    return tmp_path


def test_the_quality_and_a4_parts_of_a_run_are_merged(out: Path) -> None:
    runs = bench_report.load(out)

    assert set(bench_report.docs_of(runs["e1-service"])) == {
        "a4-one.png",
        "a4-four.pdf",
        "clean-eng.png",
    }


def test_the_latency_table_has_percentiles_and_the_failures(out: Path) -> None:
    table = bench_report.latency_tables(bench_report.load(out))

    one = next(line for line in table.splitlines() if "`a4-one.png`" in line)
    assert "| 2.50 | 3.85 |" in one  # service p50 and p95 of 1, 2, 3, 4
    four = next(line for line in table.splitlines() if "`a4-four.pdf`" in line)
    assert "fail" in four and "0/4" in four  # the acl column


def test_throughput_counts_the_time_spent_failing(out: Path) -> None:
    summary = bench_report.latency_tables(bench_report.load(out)).split("### Summary")[1]
    acl = next(line for line in summary.splitlines() if line.startswith("| acl"))
    service = next(line for line in summary.splitlines() if line.startswith("| service"))

    # acl: 4 pages ok in 4 x 1 s, plus 40 s spent failing: 4 / 44 pages/s over every doc
    assert "| 50 % |" in acl and "| 0.09 |" in acl
    # service: (4 + 16) pages in (10 + 32) s plus the quality doc (2 pages in 1 s)
    assert "| 100 % |" in service and "| 0.51 |" in service


def test_cpu_per_page_uses_every_attempted_page_including_the_cold_run(out: Path) -> None:
    summary = bench_report.latency_tables(bench_report.load(out)).split("### Summary")[1]
    acl = next(line for line in summary.splitlines() if line.startswith("| acl"))

    # 30 CPU-s over (1 + 4) pages x (4 runs + 1 cold) = 25 page-runs
    assert "| 1.20 |" in acl and "400 MiB" in acl


def test_throughput_sums_shards_and_counts_the_warm_up_pages_in_cpu(tmp_path: Path) -> None:
    def shard(start: float, wall: float, pages: int, failed: int = 0) -> dict:
        return {
            "throughput": {
                "clients": 1,
                "pages": pages,
                "failed": failed,
                "started_epoch": start,
                "ended_epoch": start + wall,
                "latency": {"p50": 4.0, "p95": 8.0},
            }
        }

    write(tmp_path, "e2-legacy-p2.shard0of2.json", shard(100.0, 30.0, 8))
    write(tmp_path, "e2-legacy-p2.shard1of2.json", shard(101.0, 39.0, 8))
    write(
        tmp_path,
        "e2-legacy-p2.service-resources.json",
        {"cpu_seconds": 120.0, "memory_peak_mib": 900},
    )

    table = bench_report.throughput_table(bench_report.load(tmp_path))

    # the two shards ran from t=100 to t=140: 16 pages in 40 s
    assert "| legacy-p2 | 2 | 16 | 40.0 | 0.40 |" in table
    # 120 CPU-s over the 16 measured pages plus the 8 warm-up pages
    assert "| 5.00 | 900 MiB |" in table


def test_the_settings_table_shows_the_worst_a4_quality(tmp_path: Path) -> None:
    write(
        tmp_path,
        "e3-default.json",
        {
            "docs": {
                "a4-eng.png": doc(1, [run(5.0)] * 3),
                "a4-eng-scan-1p.pdf": doc(1, [run(5.0, f1=97.0)] * 3),
                "clean-eng.png": doc(1, [run(1.0, f1=80.0, conf=70.0)] * 3),
            }
        },
    )

    table = bench_report.settings_table(bench_report.load(tmp_path))

    assert "| default | 5.0 | 5.0 | fail | 80.0 | 70.0 | 97.0 |" in table
