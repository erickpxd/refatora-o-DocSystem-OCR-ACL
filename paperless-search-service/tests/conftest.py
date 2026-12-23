"""Shared test setup."""

from __future__ import annotations

import os

# Protected endpoints answer 503 without a configured token. Set it before any
# test module is imported so every test file also passes when run on its own.
os.environ.setdefault("SEARCH_SERVICE_TOKEN", "test-search-token")


import pytest  # noqa: E402

from search_service import rate_limit  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_rate_limiter():
    """Every test starts with empty rate limit windows."""
    rate_limit.limiter.reset()
    yield
    rate_limit.limiter.reset()
