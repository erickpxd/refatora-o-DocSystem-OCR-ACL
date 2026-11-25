"""Environment-driven settings, including the bulk indexing limits."""

from __future__ import annotations

import pytest

from search_service.config import DEFAULT_BULK_MAX_BYTES
from search_service.config import DEFAULT_BULK_MAX_ITEMS
from search_service.config import Settings


def test_bulk_limits_have_defaults(monkeypatch) -> None:
    monkeypatch.delenv("SEARCH_BULK_MAX_ITEMS", raising=False)
    monkeypatch.delenv("SEARCH_BULK_MAX_BYTES", raising=False)

    settings = Settings.from_env()

    assert settings.bulk_max_items == DEFAULT_BULK_MAX_ITEMS == 500
    assert settings.bulk_max_bytes == DEFAULT_BULK_MAX_BYTES == 10 * 1024 * 1024


def test_bulk_limits_are_read_from_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_BULK_MAX_ITEMS", "25")
    monkeypatch.setenv("SEARCH_BULK_MAX_BYTES", "2048")

    settings = Settings.from_env()

    assert settings.bulk_max_items == 25
    assert settings.bulk_max_bytes == 2048


def test_blank_bulk_limits_fall_back_to_defaults(monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_BULK_MAX_ITEMS", "  ")

    assert Settings.from_env().bulk_max_items == DEFAULT_BULK_MAX_ITEMS


@pytest.mark.parametrize("value", ["abc", "1.5", "0", "-3"])
def test_invalid_bulk_limits_fail_loudly(monkeypatch, value: str) -> None:
    monkeypatch.setenv("SEARCH_BULK_MAX_ITEMS", value)

    with pytest.raises(ValueError, match="SEARCH_BULK_MAX_ITEMS"):
        Settings.from_env()


def test_db_workers_default_and_override(monkeypatch) -> None:
    monkeypatch.delenv("SEARCH_DB_WORKERS", raising=False)
    assert Settings.from_env().db_workers == 2

    monkeypatch.setenv("SEARCH_DB_WORKERS", "4")
    assert Settings.from_env().db_workers == 4


@pytest.mark.parametrize("value", ["abc", "0", "-1"])
def test_invalid_db_workers_fail_loudly(monkeypatch, value: str) -> None:
    monkeypatch.setenv("SEARCH_DB_WORKERS", value)

    with pytest.raises(ValueError, match="SEARCH_DB_WORKERS"):
        Settings.from_env()
