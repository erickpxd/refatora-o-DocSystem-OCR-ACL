"""Shared test setup."""

from __future__ import annotations

import os

# Protected endpoints answer 503 without a configured token. Set it before any
# test module is imported so every test file also passes when run on its own.
os.environ.setdefault("SEARCH_SERVICE_TOKEN", "test-search-token")
