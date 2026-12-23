"""Live sync scenario played by a fake monolith.

Runs the whole integration contract end to end: create -> update -> delete,
redelivery, out-of-order delivery, delete-then-stale-update, re-creation, and
a reconcile that repairs events the monolith "lost" while it was offline.

Standalone (needs only the standard library), against a running service::

    python tests/live_sync_scenario.py --base-url http://localhost:8002

``--token`` defaults to ``$SEARCH_SERVICE_TOKEN``. Every run uses document ids
and search terms with a fresh random prefix, so it can be repeated against the
same index and leaves only its own (deleted) documents behind. The exit code is
0 when every step behaved as documented.

The pytest suite imports :func:`run_scenario` and plays it in-process and over
a real HTTP socket.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any

# (method, path, json_body, query_params) -> (status_code, parsed_json)
Transport = Callable[
    [str, str, dict[str, Any] | None, dict[str, Any] | None], tuple[int, Any]
]


def urllib_transport(base_url: str, token: str) -> Transport:
    """HTTP transport using only the standard library."""

    def send(
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        url = base_url.rstrip("/") + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                payload = response.read()
                return response.status, json.loads(payload) if payload else None
        except urllib.error.HTTPError as error:
            payload = error.read()
            return error.code, json.loads(payload) if payload else None

    return send


class FakeMonolith:
    """The monolith side of live sync: a Paperless state plus an event client."""

    def __init__(self, transport: Transport) -> None:
        self._send = transport
        self.prefix = f"sync-{uuid.uuid4().hex[:10]}"
        # Letters only, so the FTS tokenizer keeps it as a single word.
        self.term = "sync" + "".join(
            chr(ord("a") + int(char, 16)) for char in uuid.uuid4().hex[:10]
        )
        self._clock = datetime.now(UTC).replace(microsecond=0)
        # What Paperless currently holds: document_id -> {"version", "content"}.
        self.paperless: dict[str, dict[str, str]] = {}

    # -- Paperless clock and state -------------------------------------------

    def tick(self) -> str:
        """Next monotonic Paperless change instant."""
        self._clock += timedelta(seconds=1)
        return self._clock.isoformat()

    def doc_id(self, name: str) -> str:
        return f"{self.prefix}-{name}"

    # -- events ---------------------------------------------------------------

    def _event(self, kind: str, name: str, version: str, content: str = "") -> dict:
        event: dict[str, Any] = {
            "event_id": uuid.uuid4().hex,
            "type": f"document.{kind}",
            "document_id": self.doc_id(name),
            "version": version,
        }
        if kind != "deleted":
            event["document"] = {
                "document_id": self.doc_id(name),
                "title": f"Documento {name}",
                "content": content,
            }
        return event

    def post(self, event: dict[str, Any]) -> dict[str, Any]:
        status, body = self._send("POST", "/api/v1/search/events", event, None)
        assert status == 200, f"event rejected ({status}): {body}"
        return dict(body)

    def create(self, name: str, content: str) -> tuple[dict[str, Any], dict[str, Any]]:
        version = self.tick()
        self.paperless[self.doc_id(name)] = {"version": version, "content": content}
        event = self._event("created", name, version, content)
        return event, self.post(event)

    def update(self, name: str, content: str) -> tuple[dict[str, Any], dict[str, Any]]:
        version = self.tick()
        self.paperless[self.doc_id(name)] = {"version": version, "content": content}
        event = self._event("updated", name, version, content)
        return event, self.post(event)

    def delete(self, name: str) -> tuple[dict[str, Any], dict[str, Any]]:
        version = self.tick()
        self.paperless.pop(self.doc_id(name), None)
        event = self._event("deleted", name, version)
        return event, self.post(event)

    # -- reads ----------------------------------------------------------------

    def search(self, term: str) -> list[str]:
        status, body = self._send(
            "GET", "/api/v1/search/query", None, {"q": term, "limit": 100}
        )
        assert status == 200, body
        return sorted(row["document_id"] for row in body["results"])

    def known(self) -> dict[str, dict[str, Any]]:
        """This run's entries in the reconcile listing, by document_id."""
        entries: dict[str, dict[str, Any]] = {}
        after: str | None = self.prefix
        while after is not None:
            status, body = self._send(
                "GET",
                "/api/v1/search/reconcile",
                None,
                {"after": after, "limit": 1000},
            )
            assert status == 200, body
            for item in body["items"]:
                if not item["document_id"].startswith(self.prefix):
                    return entries
                entries[item["document_id"]] = item
            after = body["next_after"]
        return entries

    # -- reconcile repair -----------------------------------------------------

    def reconcile(self) -> dict[str, list[str]]:
        """Diffs Paperless against the service and re-sends what is missing."""
        known = self.known()
        sent: dict[str, list[str]] = {"upserted": [], "deleted": []}
        for document_id, state in sorted(self.paperless.items()):
            entry = known.get(document_id)
            if (
                entry is None
                or entry["deleted"]
                or entry["version"] != _utc(state["version"])
            ):
                name = document_id.removeprefix(self.prefix + "-")
                event = self._event("updated", name, state["version"], state["content"])
                self.post(event)
                sent["upserted"].append(document_id)
        for document_id, entry in sorted(known.items()):
            if document_id not in self.paperless and not entry["deleted"]:
                name = document_id.removeprefix(self.prefix + "-")
                self.post(self._event("deleted", name, self.tick()))
                sent["deleted"].append(document_id)
        return sent


def _utc(version: str) -> str:
    """The service stores versions as UTC ISO-8601; mirror that for comparing."""
    return datetime.fromisoformat(version).astimezone(UTC).isoformat()


def run_scenario(monolith: FakeMonolith, log: Callable[[str], None] = print) -> None:
    """Plays the full contract; raises AssertionError on the first deviation."""
    term = monolith.term
    first = monolith.doc_id("first")

    def step(text: str) -> None:
        log(f"  - {text}")

    log(f"scenario {monolith.prefix} (search term: {term})")

    step("create -> applied and searchable")
    created, result = monolith.create("first", f"{term} versaoum")
    assert result["result"] == "applied", result
    assert result["event_id"] == created["event_id"], result
    assert monolith.search(term) == [first]

    step("redelivering the same event -> ignored (stale_version), index unchanged")
    again = monolith.post(created)
    assert (again["result"], again["reason"]) == ("ignored", "stale_version"), again
    assert monolith.search(term) == [first]

    step("update -> applied; the new text is searchable, the old one is not")
    updated, result = monolith.update("first", f"{term} versaodois")
    assert result["result"] == "applied", result
    assert first not in monolith.search("versaoum")
    assert first in monolith.search("versaodois")

    step("an older event delivered late (out of order) -> ignored")
    assert monolith.post(created)["result"] == "ignored"
    assert monolith.post(updated)["result"] == "ignored"
    assert first in monolith.search("versaodois")

    step("delete -> applied; gone from search; listed as a tombstone")
    removed, result = monolith.delete("first")
    assert result["result"] == "applied", result
    assert monolith.search(term) == []
    tombstone = monolith.known()[first]
    assert tombstone["deleted"] is True, tombstone

    step("redelivering the delete -> ignored")
    assert monolith.post(removed)["result"] == "ignored"

    step("a stale update after the delete does not resurrect the document")
    assert monolith.post(updated)["result"] == "ignored"
    assert monolith.search(term) == []

    step("a newer update re-creates the document and clears the tombstone")
    _, result = monolith.update("first", f"{term} versaotres")
    assert result["result"] == "applied", result
    assert monolith.search(term) == [first]
    assert monolith.known()[first]["deleted"] is False

    step("reconcile finds nothing to repair when in sync")
    assert monolith.reconcile() == {"upserted": [], "deleted": []}

    step("changes made while the monolith was offline are repaired by reconcile")
    # Paperless changes with no events sent: a new doc, an edit and a removal.
    second, third = monolith.doc_id("second"), monolith.doc_id("third")
    monolith.paperless[second] = {"version": monolith.tick(), "content": f"{term} novo"}
    monolith.paperless[first] = {
        "version": monolith.tick(),
        "content": f"{term} editado offline",
    }
    monolith.create("third", f"{term} efemero")  # synced, then removed offline
    monolith.paperless.pop(third)
    repaired = monolith.reconcile()
    assert repaired == {"upserted": [first, second], "deleted": [third]}, repaired
    assert monolith.search(term) == sorted([first, second])
    assert monolith.reconcile() == {"upserted": [], "deleted": []}

    step("cleanup: delete everything this run created")
    for name in ("first", "second"):
        monolith.delete(name)
    assert monolith.search(term) == []
    log("scenario passed")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8002")
    parser.add_argument("--token", default=os.getenv("SEARCH_SERVICE_TOKEN", ""))
    arguments = parser.parse_args()
    if not arguments.token:
        parser.error("a token is required (--token or SEARCH_SERVICE_TOKEN)")
    monolith = FakeMonolith(urllib_transport(arguments.base_url, arguments.token))
    try:
        run_scenario(monolith)
    except AssertionError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
