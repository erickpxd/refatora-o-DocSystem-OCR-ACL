from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from search_backfill import (
    ApiResponseError,
    run_backfill,
    run_rollback,
    to_search_payload,
)


class FakeSearchClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def request(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        return (204, None) if method == "DELETE" else (200, {"status": "indexed"})


def test_mapping_preserves_legacy_id_and_searchable_fields() -> None:
    payload = to_search_payload(
        {"id": 42, "title": "Contrato", "content": "Texto OCR", "tags": [3, "fiscal"]},
        {"3": "financeiro"},
    )
    assert payload == {
        "document_id": "42",
        "title": "Contrato",
        "content": "Texto OCR",
        "tags": ["financeiro", "fiscal"],
    }


def test_dry_run_performs_no_writes(tmp_path: Path) -> None:
    client = FakeSearchClient()
    manifest = tmp_path / "manifest.jsonl"
    result = run_backfill(
        [{"id": 1, "title": "A", "content": "B", "tags": []}],
        client,
        manifest,
        dry_run=True,
    )
    assert result == {"read": 1, "indexed": 1, "failed": 0}
    assert client.calls == []
    assert not manifest.exists()


def test_apply_is_repeatable_and_manifest_drives_scoped_rollback(
    tmp_path: Path,
) -> None:
    client = FakeSearchClient()
    manifest = tmp_path / "manifest.jsonl"
    docs = [{"id": 7, "title": "A", "content": "B", "tags": []}]
    assert run_backfill(docs, client, manifest, dry_run=False)["failed"] == 0
    assert run_backfill(docs, client, manifest, dry_run=False)["failed"] == 0
    lines = [json.loads(line) for line in manifest.read_text().splitlines()]
    assert lines == [{"document_id": "7"}, {"document_id": "7"}]

    result = run_rollback(client, manifest)
    assert result == {"requested": 1, "removed": 1, "failed": 0}
    deletes = [call for call in client.calls if call[0] == "DELETE"]
    assert deletes == [("DELETE", "/api/v1/search/index/7", None)]


def test_repeated_rollback_accepts_an_already_missing_document(tmp_path: Path) -> None:
    class DeletedSearchClient:
        def request(self, method, path):
            code = "document_not_found" if path.endswith("/7") else "unknown_route"
            raise ApiResponseError("Not found", status=404, code=code)

    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text('{"document_id": "7"}\n{"document_id": "8"}\n')
    result = run_rollback(DeletedSearchClient(), manifest)
    assert result == {"requested": 2, "removed": 0, "failed": 1}
