"""Makes the vendored ACL client importable (see e2e/vendor/SOURCE.md).

``E2E_ACL_SRC`` points at another copy of the package (the monolith's own ``poc/acl/src``) to
try the tests against the live ACL instead of the snapshot: ``scripts/e2e.sh`` sets it when
``E2E_LIVE=1``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

VENDOR = Path(__file__).resolve().parent / "vendor"
sys.path.insert(0, os.environ.get("E2E_ACL_SRC") or str(VENDOR))
