"""Test-suite wide setup.

The rate limit must not make unrelated tests flaky: they all post from the same
client address with the same token within a minute. So the suite runs with limits
far above anything a test sends, and the counters start empty for every test.
``tests/test_rate_limit.py`` lowers the limits on purpose, per test.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

# Read when ocr_service.main is imported, which happens at collection time.
os.environ.setdefault("OCR_SERVICE_TOKEN", "test-ocr-token")
os.environ["OCR_RATE_LIMIT_TOKEN_REQUESTS"] = "100000"
os.environ["OCR_RATE_LIMIT_IP_REQUESTS"] = "100000"


@pytest.fixture(autouse=True)
def _fresh_rate_limit_counters() -> Iterator[None]:
    from ocr_service import ratelimit

    ratelimit.limiter.reset()
    yield
    ratelimit.limiter.reset()
