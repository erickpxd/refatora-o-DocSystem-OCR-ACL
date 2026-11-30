"""The vendored copy of the monolith's ACL and interop suite has not been edited by hand.

``e2e/vendor`` is a snapshot (this repository's pipeline cannot clone the monolith), so its only
value is being *the monolith's code*. A hand edit would silently turn the end-to-end tests into
tests of something else; these checks make that fail loudly. Refresh it with
``scripts/e2e-sync.sh``, which rewrites ``SOURCE.sha256``.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

VENDOR = Path(__file__).resolve().parent.parent / "e2e" / "vendor"

pytestmark = pytest.mark.skipif(not VENDOR.is_dir(), reason="e2e/ is not part of this checkout")


def recorded() -> dict[str, str]:
    lines = (VENDOR / "SOURCE.sha256").read_text().splitlines()
    return {name.strip(): digest for digest, name in (line.split(maxsplit=1) for line in lines)}


def actual() -> dict[str, str]:
    files = [
        p
        for p in VENDOR.rglob("*")
        if p.is_file()
        and "__pycache__" not in p.parts
        and p.name not in {"SOURCE.md", "SOURCE.sha256"}
    ]
    return {str(p.relative_to(VENDOR)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def test_every_vendored_file_matches_its_recorded_hash() -> None:
    assert actual() == recorded(), "e2e/vendor was edited by hand: run scripts/e2e-sync.sh instead"


def test_the_snapshot_has_the_client_and_the_interop_suite() -> None:
    names = set(recorded())

    assert {"paperless_ocr_acl/client.py", "paperless_ocr_acl/contracts.py"} <= names
    assert "test_acl_ocr_service_interop.py" in names


def test_the_provenance_note_names_a_commit_and_a_date() -> None:
    note = (VENDOR / "SOURCE.md").read_text()

    assert re.search(r"last commit touching these paths: `[0-9a-f]{7,} \d{4}-\d{2}-\d{2}", note)
    assert re.search(r"copied on: \d{4}-\d{2}-\d{2}", note)
    assert "uncommitted changes" not in note, "the snapshot was taken from a dirty monolith tree"
