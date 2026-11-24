"""OCR_PAGE_PARALLELISM and the CPU count it defaults to."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("OCR_SERVICE_TOKEN", "test-ocr-token")

from ocr_service import config


def fake_cgroup(monkeypatch: pytest.MonkeyPatch, files: dict[str, str]) -> None:
    def read_text(self: Path, *_a: object, **_k: object) -> str:
        try:
            return files[str(self)]
        except KeyError:
            raise FileNotFoundError(str(self)) from None

    monkeypatch.setattr(config.Path, "read_text", read_text)


def test_a_cgroup_v2_quota_is_read_in_cpus(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_cgroup(monkeypatch, {"/sys/fs/cgroup/cpu.max": "200000 100000\n"})

    assert config._cgroup_cpu_quota() == 2.0


def test_no_quota_means_unlimited(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_cgroup(monkeypatch, {"/sys/fs/cgroup/cpu.max": "max 100000\n"})

    assert config._cgroup_cpu_quota() is None


def test_a_cgroup_v1_quota_is_read_when_v2_is_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_cgroup(
        monkeypatch,
        {
            "/sys/fs/cgroup/cpu/cpu.cfs_quota_us": "150000\n",
            "/sys/fs/cgroup/cpu/cpu.cfs_period_us": "100000\n",
        },
    )

    assert config._cgroup_cpu_quota() == 1.5


def test_a_v1_quota_of_minus_one_is_unlimited(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_cgroup(
        monkeypatch,
        {
            "/sys/fs/cgroup/cpu/cpu.cfs_quota_us": "-1\n",
            "/sys/fs/cgroup/cpu/cpu.cfs_period_us": "100000\n",
        },
    )

    assert config._cgroup_cpu_quota() is None


def test_without_cgroup_files_there_is_no_quota(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_cgroup(monkeypatch, {})

    assert config._cgroup_cpu_quota() is None


def test_the_quota_lowers_the_cpu_count_the_host_reports(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config.os, "sched_getaffinity", lambda _pid: set(range(16)))
    fake_cgroup(monkeypatch, {"/sys/fs/cgroup/cpu.max": "150000 100000"})

    assert config.available_cpus() == 2  # 1.5 CPUs round up: a fraction of a CPU is still a CPU


def test_a_quota_never_raises_the_count_above_the_affinity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config.os, "sched_getaffinity", lambda _pid: {0, 1})
    fake_cgroup(monkeypatch, {"/sys/fs/cgroup/cpu.max": "800000 100000"})

    assert config.available_cpus() == 2


def test_a_tiny_quota_still_leaves_one_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config.os, "sched_getaffinity", lambda _pid: set(range(16)))
    fake_cgroup(monkeypatch, {"/sys/fs/cgroup/cpu.max": "10000 100000"})

    assert config.available_cpus() == 1


@pytest.mark.parametrize(("cpus", "expected"), [(1, 1), (2, 2), (4, 4), (16, 8)])
def test_automatic_parallelism_follows_the_cpus_up_to_a_ceiling(
    monkeypatch: pytest.MonkeyPatch, cpus: int, expected: int
) -> None:
    monkeypatch.delenv("OCR_PAGE_PARALLELISM", raising=False)
    monkeypatch.setattr(config, "available_cpus", lambda: cpus)

    assert config.page_parallelism_from_env() == expected


def test_zero_is_automatic_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OCR_PAGE_PARALLELISM", "0")
    monkeypatch.setattr(config, "available_cpus", lambda: 3)

    assert config.page_parallelism_from_env() == 3


def test_an_explicit_value_wins_over_the_cpu_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OCR_PAGE_PARALLELISM", "1")
    monkeypatch.setattr(config, "available_cpus", lambda: 16)

    assert config.page_parallelism_from_env() == 1  # the old, sequential behaviour


@pytest.mark.parametrize("value", ["-1", "33", "lots"])
def test_an_invalid_value_stops_the_service_at_startup(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("OCR_PAGE_PARALLELISM", value)

    with pytest.raises(ValueError):
        config.page_parallelism_from_env()


def test_worker_concurrency_defaults_to_one_document_per_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OCR_WORKER_CONCURRENCY", raising=False)

    assert config.Settings.from_env().worker_concurrency == 1


def test_worker_concurrency_is_configurable_and_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OCR_WORKER_CONCURRENCY", "3")
    assert config.Settings.from_env().worker_concurrency == 3

    monkeypatch.setenv("OCR_WORKER_CONCURRENCY", "0")
    with pytest.raises(ValueError, match="OCR_WORKER_CONCURRENCY"):
        config.Settings.from_env()
