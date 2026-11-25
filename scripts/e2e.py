"""End-to-end scenario against a running Search Service, as the monolith uses it.

Run it through ``make e2e``, which starts the service with Compose and tears it
down afterwards. To point it at any running instance instead::

    python scripts/e2e.py --base-url http://127.0.0.1:8002 \
        --read-token "$READ" --write-token "$WRITE"

What it plays, in order (each check is recorded, a failure does not stop the
others, and the exit code is 1 when any check failed):

1. contract: unauthenticated health, 401 without/with a wrong token, 403 when a
   token lacks the scope;
2. backfill: a bulk seed of Paperless-like documents, with one invalid item
   reported as failed without rejecting the rest, and an idempotent re-seed;
3. query contract: text, accents, tag/correspondent/type/date filters,
   ``title_only``, ranking, pagination and ``total``;
4. live sync: create -> update -> delete propagation, redelivery, out-of-order
   events, re-creation and reconcile, played by the fake monolith client of
   ``tests/live_sync_scenario.py``;
5. rollback: ``DELETE /index/{id}`` removes the projection, a repeat is 404, and
   re-indexing restores it;
6. cleanup: everything the run created is gone.

A Markdown and a JSON report (no secrets, no document text) are written to
``--evidence-dir`` (default ``docs/evidence``) for the final report.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from live_sync_scenario import FakeMonolith  # noqa: E402
from live_sync_scenario import run_scenario  # noqa: E402

QUERY = "/api/v1/search/query"
INDEX = "/api/v1/search/index"
BULK = "/api/v1/search/index/bulk"


class Api:
    """Minimal HTTP client; counts requests for the report."""

    def __init__(self, base_url: str, read_token: str, write_token: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.read_token = read_token
        self.write_token = write_token
        self.requests = 0

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        params: dict[str, Any] | None = None,
        token: str | None = None,
    ) -> tuple[int, Any]:
        self.requests += 1
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            url,
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers=headers,
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                payload = response.read()
                return response.status, json.loads(payload) if payload else None
        except urllib.error.HTTPError as error:
            payload = error.read()
            try:
                return error.code, json.loads(payload) if payload else None
            except ValueError:
                return error.code, None

    def read(self, path: str, params: dict[str, Any] | None = None):
        return self.call("GET", path, params=params, token=self.read_token)

    def write(self, method: str, path: str, body: Any = None):
        return self.call(method, path, body, token=self.write_token)

    def monolith_transport(self):
        """Scoped like the monolith: queries read, events and reconcile write."""

        def send(method, path, body=None, params=None):
            token = self.read_token if path == QUERY else self.write_token
            return self.call(method, path, body, params, token=token)

        return send


@dataclass
class Check:
    group: str
    name: str
    passed: bool = False
    seconds: float = 0.0
    detail: str = ""
    log: list[str] = field(default_factory=list)


def _failing_line(error: BaseException) -> str:
    """The assertion that failed, for a bare ``assert`` without a message."""
    frame = traceback.extract_tb(error.__traceback__)[-1]
    return f"{(frame.line or 'assertion failed').strip()} (line {frame.lineno})"


class Report:
    def __init__(self) -> None:
        self.checks: list[Check] = []

    def run(self, group: str, name: str, test: Callable[[list[str]], None]) -> None:
        check = Check(group, name)
        started = time.perf_counter()
        try:
            test(check.log)
            check.passed = True
        except AssertionError as error:
            check.detail = str(error) or _failing_line(error)
        except Exception as error:  # a crash is a failed check, not a lost report
            check.detail = f"{type(error).__name__}: {error}"
        check.seconds = time.perf_counter() - started
        mark = "PASS" if check.passed else "FAIL"
        print(f"[{mark}] {group}: {name} ({check.seconds * 1000:.0f} ms)")
        if not check.passed:
            print(f"       {check.detail}", file=sys.stderr)
        self.checks.append(check)

    @property
    def failed(self) -> list[Check]:
        return [check for check in self.checks if not check.passed]


# -- fixture corpus --------------------------------------------------------------


def corpus(run: str, term: str) -> list[dict[str, Any]]:
    """Paperless-like documents; every one carries the run's unique term."""

    def doc(name, title, content, tags, correspondent, kind, created):
        return {
            "document_id": f"{run}-{name}",
            "title": title,
            "content": f"{term} {content}",
            "tags": tags,
            "correspondent": correspondent,
            "document_type": kind,
            "created": created,
        }

    fiscal = {"id": 1, "name": "fiscal"}
    juridico = {"id": 2, "name": "juridico"}
    return [
        doc(
            "fatura-1",
            f"Fatura {term}",
            "pagamento mensal",
            [fiscal],
            "Globex Indústria",
            "Fatura",
            "2026-01-10",
        ),
        doc(
            "fatura-2",
            "Fatura de servicos",
            "pagamento trimestral",
            [fiscal],
            "Acme Corp",
            "Fatura",
            "2026-03-05",
        ),
        doc(
            "contrato-1",
            "Contrato de locacao",
            "clausulas e prazos",
            [juridico],
            "Globex Indústria",
            "Contrato",
            "2026-02-20",
        ),
        doc(
            "contrato-2",
            "Contrato fiscal",
            "clausulas fiscais",
            [fiscal, juridico],
            "Acme Corp",
            "Contrato",
            "2026-06-15",
        ),
        doc("ata-1", "Ata da reuniao", "decisoes", [], "Initech", "Ata", None),
    ]


def ids(rows: list[dict[str, Any]], run: str) -> list[str]:
    return sorted(row["document_id"].removeprefix(f"{run}-") for row in rows)


def new_term() -> str:
    # Letters only, so the FTS tokenizer keeps it a single word.
    return "e2e" + "".join(chr(ord("a") + int(c, 16)) for c in uuid.uuid4().hex[:12])


# -- the scenario ----------------------------------------------------------------


def play(api: Api, report: Report) -> None:
    run = f"e2e-{uuid.uuid4().hex[:8]}"
    term = new_term()
    documents = corpus(run, term)

    def search(**params: Any) -> dict[str, Any]:
        status, body = api.read(QUERY, {"q": term, "limit": 100, **params})
        assert status == 200, (status, body)
        return body

    # 1. contract ------------------------------------------------------------
    def health(_: list[str]) -> None:
        status, body = api.call("GET", "/health")
        assert status == 200 and body["status"] == "ok", (status, body)
        assert body["storage"] == "sqlite", body

    def no_token(_: list[str]) -> None:
        assert api.call("GET", QUERY, params={"q": "x"})[0] == 401
        assert api.call("POST", BULK, {"documents": []})[0] == 401

    def wrong_token(_: list[str]) -> None:
        status, _body = api.call("GET", QUERY, params={"q": "x"}, token="wrong")
        assert status == 401, status

    def scopes(_: list[str]) -> None:
        status, _body = api.call("POST", INDEX, documents[0], token=api.read_token)
        assert status == 403, f"read token on a write route: {status}"
        status, _body = api.call("GET", QUERY, params={"q": "x"}, token=api.write_token)
        assert status == 403, f"write token on a read route: {status}"

    report.run("contract", "health is public and reports storage", health)
    report.run("contract", "401 without a token", no_token)
    report.run("contract", "401 with a wrong token", wrong_token)
    report.run("contract", "403 when the token lacks the scope", scopes)

    # 2. backfill --------------------------------------------------------------
    def seed(log: list[str]) -> None:
        invalid = {"document_id": f"{run}-broken", "content": "no title"}
        status, body = api.write("POST", BULK, {"documents": [*documents, invalid]})
        assert status == 200, (status, body)
        assert (body["total"], body["indexed"], body["failed"]) == (
            len(documents) + 1,
            len(documents),
            1,
        ), body
        failed = [item for item in body["results"] if item["status"] == "failed"]
        assert failed[0]["document_id"] == f"{run}-broken", failed
        log.append(f"{body['indexed']} indexed, {body['failed']} failed (invalid item)")
        assert search()["total"] == len(documents)

    def reseed(_: list[str]) -> None:
        status, body = api.write("POST", BULK, {"documents": documents})
        assert status == 200 and body["indexed"] == len(documents), body
        assert search()["total"] == len(documents), "re-seeding duplicated rows"

    report.run("backfill", "bulk seed with one invalid item", seed)
    report.run("backfill", "re-seeding is idempotent", reseed)

    # 3. query contract ---------------------------------------------------------
    def text_and_shape(_: list[str]) -> None:
        body = search()
        assert body["total"] == len(documents), body["total"]
        assert (body["limit"], body["offset"]) == (100, 0)
        top = body["results"][0]
        for key in ("document_id", "title", "score", "snippet", "tags", "created"):
            assert key in top, f"result misses {key}"
        assert top["score"] > 0
        assert top["document_id"] == f"{run}-fatura-1", "title match must rank first"

    def accents(_: list[str]) -> None:
        status, body = api.read(QUERY, {"q": "industria", "limit": 100})
        assert status == 200, body
        found = {row["document_id"] for row in body["results"]}
        assert {f"{run}-fatura-1", f"{run}-contrato-1"} <= found, found

    def tag_filters(_: list[str]) -> None:
        assert ids(search(tags="fiscal")["results"], run) == [
            "contrato-2",
            "fatura-1",
            "fatura-2",
        ]
        both = search(tags=["fiscal", "juridico"], tags_match="all")
        assert ids(both["results"], run) == ["contrato-2"]
        either = search(tags="2,1", tags_match="any")
        assert ids(either["results"], run) == [
            "contrato-1",
            "contrato-2",
            "fatura-1",
            "fatura-2",
        ]

    def metadata_filters(_: list[str]) -> None:
        by_person = search(correspondent="acme corp")
        assert ids(by_person["results"], run) == ["contrato-2", "fatura-2"]
        by_type = search(document_type="Contrato", tags="fiscal")
        assert ids(by_type["results"], run) == ["contrato-2"]

    def date_filters(_: list[str]) -> None:
        window = search(created_after="2026-02-01", created_before="2026-03-05")
        assert ids(window["results"], run) == ["contrato-1", "fatura-2"]
        undated = search(created_after="2000-01-01")
        assert f"{run}-ata-1" not in {r["document_id"] for r in undated["results"]}

    def title_only(_: list[str]) -> None:
        assert ids(search(title_only="true")["results"], run) == ["fatura-1"]

    def pagination(_: list[str]) -> None:
        pages = [search(limit=2, offset=offset) for offset in (0, 2, 4)]
        assert [len(page["results"]) for page in pages] == [2, 2, 1]
        assert {page["total"] for page in pages} == {len(documents)}
        walked = [row["document_id"] for page in pages for row in page["results"]]
        assert len(set(walked)) == len(documents), "a page repeated a document"
        assert walked == [row["document_id"] for row in search()["results"]]

    def filters_narrow_never_widen(_: list[str]) -> None:
        assert search(tags="fiscal")["total"] <= search()["total"]
        assert search(tags="nonexistent")["total"] == 0

    report.run("query", "text match, result shape and ranking", text_and_shape)
    report.run("query", "accent-insensitive prefix match", accents)
    report.run("query", "tag filters (all / any, by name and id)", tag_filters)
    report.run("query", "correspondent and document type filters", metadata_filters)
    report.run("query", "created date range, undated excluded", date_filters)
    report.run("query", "title_only", title_only)
    report.run("query", "pagination keeps total and order", pagination)
    report.run("query", "filters narrow, never widen", filters_narrow_never_widen)

    # 4. live sync, played by the simulated monolith -----------------------------
    def live_sync(log: list[str]) -> None:
        monolith = FakeMonolith(api.monolith_transport())
        run_scenario(monolith, log=log.append)

    report.run(
        "live sync",
        "create -> update -> delete, redelivery, reordering, reconcile",
        live_sync,
    )

    # 5. rollback ------------------------------------------------------------------
    target = documents[0]["document_id"]

    def rollback_delete(_: list[str]) -> None:
        assert api.write("DELETE", f"{INDEX}/{target}")[0] == 204
        assert target not in {r["document_id"] for r in search()["results"]}
        assert search()["total"] == len(documents) - 1

    def rollback_repeat(_: list[str]) -> None:
        status, body = api.write("DELETE", f"{INDEX}/{target}")
        assert status == 404 and body["code"] == "document_not_found", (status, body)
        assert search()["total"] == len(documents) - 1, "a repeat touched the index"

    def rollback_restore(_: list[str]) -> None:
        assert api.write("POST", INDEX, documents[0])[0] == 200
        assert search()["total"] == len(documents)
        assert search()["results"][0]["document_id"] == target

    report.run("rollback", "DELETE removes the projection (204)", rollback_delete)
    report.run("rollback", "a repeated DELETE is 404 and harmless", rollback_repeat)
    report.run("rollback", "re-indexing restores the document", rollback_restore)

    # 6. cleanup ------------------------------------------------------------------
    def cleanup(_: list[str]) -> None:
        for document in documents:
            status, _body = api.write("DELETE", f"{INDEX}/{document['document_id']}")
            assert status in (204, 404), (document["document_id"], status)
        assert search()["total"] == 0, "documents left behind"

    report.run("cleanup", "everything the run created is removed", cleanup)


# -- evidence --------------------------------------------------------------------


def write_evidence(
    report: Report, api: Api, directory: Path, started: datetime, health: dict
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    passed = len(report.checks) - len(report.failed)
    data = {
        "started_at": started.isoformat(timespec="seconds"),
        "duration_seconds": round(sum(c.seconds for c in report.checks), 2),
        "service": health,
        "requests": api.requests,
        "passed": passed,
        "failed": len(report.failed),
        "checks": [
            {
                "group": c.group,
                "name": c.name,
                "passed": c.passed,
                "ms": round(c.seconds * 1000),
                **({"detail": c.detail} if c.detail else {}),
            }
            for c in report.checks
        ],
    }
    (directory / "e2e-report.json").write_text(json.dumps(data, indent=2) + "\n")

    lines = [
        "# E2E evidence: Search Service integration",
        "",
        f"- Result: **{'PASSED' if not report.failed else 'FAILED'}** "
        f"({passed}/{len(report.checks)} checks)",
        f"- Started: {data['started_at']} UTC",
        f"- Service: `{health.get('service', '?')}`, "
        f"storage `{health.get('storage', '?')}`",
        f"- HTTP requests: {api.requests}; checks time: {data['duration_seconds']} s",
        "",
        "| Group | Check | Result | ms |",
        "| --- | --- | --- | ---: |",
    ]
    for c in report.checks:
        result = "pass" if c.passed else f"**FAIL** {c.detail}"
        lines.append(f"| {c.group} | {c.name} | {result} | {round(c.seconds * 1000)} |")
    live = next((c for c in report.checks if c.group == "live sync"), None)
    if live and live.log:
        lines += ["", "## Live sync steps played by the simulated monolith", ""]
        lines += ["```text", *live.log, "```"]
    lines.append("")
    (directory / "e2e-report.md").write_text("\n".join(lines))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8002")
    parser.add_argument("--read-token", default=os.getenv("SEARCH_SERVICE_READ_TOKEN"))
    parser.add_argument(
        "--write-token", default=os.getenv("SEARCH_SERVICE_WRITE_TOKEN")
    )
    parser.add_argument("--evidence-dir", type=Path, default=ROOT / "docs" / "evidence")
    args = parser.parse_args()
    if not (args.read_token and args.write_token):
        parser.error("--read-token and --write-token (or the env variables) required")

    api = Api(args.base_url, args.read_token, args.write_token)
    started = datetime.now(UTC)
    try:
        status, health = api.call("GET", "/health")
    except OSError as error:  # refused, unreachable, timed out
        print(f"service not reachable at {args.base_url}: {error}", file=sys.stderr)
        return 2
    if status != 200:
        print(
            f"service not healthy at {args.base_url}: {status} {health}",
            file=sys.stderr,
        )
        return 2
    report = Report()
    play(api, report)
    write_evidence(report, api, args.evidence_dir, started, health)
    print(
        f"\n{len(report.checks) - len(report.failed)}/{len(report.checks)} checks "
        f"passed; evidence in {args.evidence_dir}"
    )
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
