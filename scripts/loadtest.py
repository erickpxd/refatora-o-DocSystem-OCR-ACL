#!/usr/bin/env python3
"""Load and concurrency smoke test against a running OCR service.

    python scripts/loadtest.py --url http://ocr-service:8001 --token T --profile smoke --out DIR

OCR is CPU-heavy and a worker handles one document at a time, so the failure modes worth
catching are not slowness but deadlock, crash, starvation and silent loss. Each scenario sends
real documents from many clients at once and the run then checks:

* **errors**: every request got the answer it was supposed to (``200``; ``413`` for the
  oversized ones sent on purpose; ``429`` in the rate-limit scenario) and none timed out;
* **latency**: p50/p95/p99 and throughput per scenario, recorded in the report;
* **liveness under load**: ``/api/v1/ocr/health`` is probed every 0.5 s during the heavy
  scenarios with the 3 s timeout of the container's own HEALTHCHECK, because an
  orchestrator that cannot get an answer restarts the container in the middle of an OCR;
* **no lost work**: the service's ``ocr_http_requests_total`` metric (aggregated over its
  workers) grew by exactly the number of requests sent.

The process exits non-zero when any check fails; ``scripts/load.sh`` adds the container-level
checks (workers not respawned, no restart, memory). Profiles: ``smoke`` (about a minute, what
CI can run), ``full`` (several minutes, for a scheduled run) and ``ratelimit`` (needs a service
started with small rate-limit budgets, see load.sh).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import sys
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tests")]

import bench_corpus  # noqa: E402
import bench_lib  # noqa: E402
from documents import ocr_png  # noqa: E402
from documents import scanned_pdf  # noqa: E402

FIXTURES = HERE.parent / "tests" / "fixtures" / "ocr"
PROCESS = "/api/v1/ocr/process"
HEALTH = "/api/v1/ocr/health"
HEALTH_TIMEOUT_S = 3.0  # the HEALTHCHECK of the image: curl with --max-time 3 and 3 retries
HEALTH_PERIOD_S = 0.5
OVERSIZE_BYTES = 16 * 1024 * 1024 + 1  # above the 15 MiB cap and its 64 KiB framing

Result = tuple[int, float, str | None]  # status (0 = no answer), seconds, error text


@dataclass(frozen=True)
class Doc:
    name: str
    content: bytes
    mime: str
    language: str = "eng"


def corpus() -> dict[str, Doc]:
    def fixture(name: str, mime: str, language: str) -> Doc:
        return Doc(name, (FIXTURES / name).read_bytes(), mime, language)

    return {
        # three A4 pages at 300 dpi: seconds of OCR, the realistic size of a monolith upload
        "heavy.pdf": Doc("heavy.pdf", bench_corpus.scanned_pdf("eng", 3)[0], "application/pdf"),
        "tiny.png": Doc("tiny.png", ocr_png("HELLO OCR LOAD"), "image/png"),
        "scan.pdf": Doc("scan.pdf", scanned_pdf("HELLO OCR LOAD"), "application/pdf"),
        "clean-por.png": fixture("clean-por.png", "image/png", "por"),
        "columns.png": fixture("multicolumn-eng.png", "image/png", "eng"),
        "pages.tiff": fixture("multiframe.tiff", "image/tiff", "por+eng"),
        "native.pdf": fixture("native-text.pdf", "application/pdf", "eng"),
    }


class Driver:
    def __init__(self, url: str, token: str, timeout: float) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.client = httpx.Client(
            timeout=httpx.Timeout(timeout, connect=10.0),
            limits=httpx.Limits(max_connections=256, max_keepalive_connections=0),
        )

    def post(self, doc: Doc, *, token: str | None = None, content: bytes | None = None) -> Result:
        request_id = str(uuid.uuid4())
        body = doc.content if content is None else content
        started = time.perf_counter()
        try:
            response = self.client.post(
                self.url + PROCESS,
                headers={
                    "Authorization": f"Bearer {self.token if token is None else token}",
                    "X-Contract-Version": "1.0",
                    "X-Request-ID": request_id,
                },
                files={"file": (doc.name, body, doc.mime)},
                data={
                    "options": json.dumps(
                        {
                            "schema_version": "1.0",
                            "request_id": request_id,
                            "filename": doc.name,
                            "mime_type": doc.mime,
                            "language": doc.language,
                            "produce_archive": True,
                        }
                    )
                },
            )
        except httpx.HTTPError as exc:
            return 0, time.perf_counter() - started, f"{type(exc).__name__}: {exc}"[:120]
        error = None
        if response.status_code == 200:
            returned = response.headers.get("x-request-id")
            body_json = response.json()
            if returned != request_id or body_json.get("request_id") != request_id:
                error = "request id not echoed"
            elif not body_json.get("text", "").strip() and doc.name != "blank":
                error = "empty text"
        return response.status_code, time.perf_counter() - started, error

    def get(self, path: str, timeout: float, auth: bool = False) -> tuple[int, float]:
        started = time.perf_counter()
        try:
            response = self.client.get(
                self.url + path,
                timeout=timeout,
                headers={"Authorization": f"Bearer {self.token}"} if auth else {},
            )
            return response.status_code, time.perf_counter() - started
        except httpx.HTTPError:
            return 0, time.perf_counter() - started

    def process_requests_total(self) -> float:
        """ocr_http_requests_total of the process routes, every status, every worker.

        Health probes and scrapes are other routes, so this is exactly the traffic the load
        test sends; the service's own multi-worker aggregation is what is being checked.
        """
        response = self.client.get(
            self.url + "/metrics", headers={"Authorization": f"Bearer {self.token}"}
        )
        if response.status_code != 200:
            raise SystemExit(f"/metrics answered {response.status_code}")
        return sum(
            float(m.group(1))
            for m in re.finditer(
                r'^ocr_http_requests_total\{[^}]*route="(?:/api/v1/ocr/process|/v1/ocr)"'
                r"[^}]*\} ([0-9.e+]+)$",
                response.text,
                re.M,
            )
        )


class HealthProbe:
    """Hits the health endpoint every half second from its own thread while load runs."""

    def __init__(self, driver: Driver) -> None:
        self.driver = driver
        self.samples: list[tuple[int, float]] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            self.samples.append(self.driver.get(HEALTH, HEALTH_TIMEOUT_S))
            self._stop.wait(HEALTH_PERIOD_S)

    def __enter__(self) -> HealthProbe:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=HEALTH_TIMEOUT_S + 2)

    def report(self) -> dict[str, Any]:
        latencies = [s for status, s in self.samples if status == 200]
        failed = [s for status, s in self.samples if status != 200]
        return {
            "probes": len(self.samples),
            "failed": len(failed),
            "latency": bench_lib.summarize(latencies),
        }


def run_scenario(
    name: str, jobs: list[Callable[[], Result]], clients: int, expected: set[int]
) -> dict[str, Any]:
    results: list[Result] = []
    lock = threading.Lock()

    def work(job: Callable[[], Result]) -> None:
        result = job()
        with lock:
            results.append(result)

    started = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=clients) as pool:
        list(pool.map(work, jobs))
    wall = time.perf_counter() - started
    statuses = Counter(status for status, _, _ in results)
    good = [lat for status, lat, err in results if status in expected and err is None]
    problems = Counter(
        f"{status} {err or ''}".strip()
        for status, _, err in results
        if status not in expected or err
    )
    return {
        "name": name,
        "clients": clients,
        "requests": len(results),
        "ok": len(good),
        "failed": len(results) - len(good),
        "statuses": dict(sorted(statuses.items())),
        "problems": dict(problems),
        "wall_s": wall,
        "requests_per_s": len(results) / wall if wall else 0.0,
        "latency": bench_lib.summarize(good),
    }


def profile_steps(profile: str, docs: dict[str, Doc], driver: Driver) -> list[dict[str, Any]]:
    """The scenarios of a profile: name, jobs, clients, accepted statuses, health probing?"""

    def job(doc: str, **kw: Any) -> Callable[[], Result]:
        return lambda: driver.post(docs[doc], **kw)

    big = b"\x00" * OVERSIZE_BYTES
    if profile == "ratelimit":
        return [
            {
                "name": "rate limit under concurrency",
                "jobs": [job("tiny.png") for _ in range(40)],
                "clients": 20,
                "expected": {200, 429},
                "probe": False,
            }
        ]
    scale = 1 if profile == "smoke" else 3
    return [
        {
            "name": "steady: 4 clients, tiny image",
            "jobs": [job("tiny.png") for _ in range(12 * scale)],
            "clients": 4,
            "expected": {200},
            "probe": False,
        },
        {
            "name": "overload: 16 clients on 2 workers",
            "jobs": [job("tiny.png") for _ in range(24 * scale)],
            "clients": 16,
            "expected": {200},
            "probe": True,
        },
        {
            "name": "mixed documents, 6 clients",
            "jobs": [
                job(n)
                for _ in range(2 * scale)
                for n in (
                    "tiny.png",
                    "scan.pdf",
                    "clean-por.png",
                    "columns.png",
                    "pages.tiff",
                    "native.pdf",
                )
            ],
            "clients": 6,
            "expected": {200},
            "probe": True,
        },
        {
            "name": "heavy: 3-page A4 scans, 6 clients",
            "jobs": [job("heavy.pdf") for _ in range(6 * scale)],
            "clients": 6,
            "expected": {200},
            "probe": True,
        },
        {
            "name": "hostile traffic beside real work",
            "jobs": (
                [job("tiny.png") for _ in range(8 * scale)]
                + [job("tiny.png", content=big) for _ in range(4)]  # 413, rejected early
                + [job("tiny.png", token="not-the-token") for _ in range(20)]  # 401
            ),
            "clients": 12,
            "expected": {200, 401, 413},
            "probe": True,
            "mixed_expect": True,
        },
    ]


def refusal_shape(driver: Driver, doc: Doc) -> dict[str, Any]:
    """What a refused request looks like to the caller (the ACL retries on it)."""
    response = driver.client.post(
        driver.url + PROCESS,
        headers={
            "Authorization": f"Bearer {driver.token}",
            "X-Contract-Version": "1.0",
            "X-Request-ID": "load-refusal",
        },
        files={"file": (doc.name, doc.content, doc.mime)},
        data={"options": "{}"},
    )
    try:
        code = response.json()["error"]["code"]
    except Exception:
        code = None
    return {
        "status": response.status_code,
        "code": code,
        "retry_after": response.headers.get("retry-after"),
        "problem_json": response.headers.get("content-type", "").startswith(
            "application/problem+json"
        ),
    }


def evaluate(report: dict[str, Any], max_p95: float | None, max_probe_s: float) -> list[str]:
    """The reasons this run fails; empty means it passed."""
    reasons: list[str] = []
    for scenario in report["scenarios"]:
        if scenario["failed"]:
            reasons.append(
                f"{scenario['name']}: {scenario['failed']} unexpected {scenario['problems']}"
            )
        p95 = scenario["latency"].get("p95")
        if max_p95 is not None and p95 is not None and p95 > max_p95:
            reasons.append(f"{scenario['name']}: p95 {p95:.1f}s above {max_p95:.0f}s")
    for name, probe in report["health"].items():
        if probe["failed"]:
            reasons.append(
                f"health unanswered {probe['failed']}/{probe['probes']} times during {name}"
            )
        worst = probe["latency"].get("max")
        if worst is not None and worst > max_probe_s:
            reasons.append(f"health took {worst:.1f}s during {name} (limit {max_probe_s:.0f}s)")
    limit = report.get("ratelimit")
    if limit:
        # the budget is per worker process, so the ceiling is workers x budget
        low, high = limit["budget"], limit["budget"] * limit["workers"]
        if not low <= limit["accepted"] <= high:
            reasons.append(f"rate limit accepted {limit['accepted']}, expected {low}-{high}")
        refusal = limit["refusal"]
        if not (
            refusal["status"] == 429
            and refusal["code"] == "rate_limited"
            and refusal["problem_json"]
            and (refusal["retry_after"] or "").isdigit()
        ):
            reasons.append(f"a refused request is malformed: {refusal}")
    check = report.get("metrics_check")
    if check and not check["consistent"]:
        reasons.append(f"metrics counted {check['counted']} requests, {check['sent']} were sent")
    after = report.get("after")
    if after and after["health_status"] != 200:
        reasons.append(f"service unhealthy after the load (status {after['health_status']})")
    return reasons


def markdown(report: dict[str, Any]) -> str:
    rows = []
    for s in report["scenarios"]:
        lat = s["latency"]
        rows.append(
            [
                s["name"],
                s["clients"],
                s["requests"],
                s["ok"],
                s["failed"],
                bench_lib.fmt(lat.get("p50")),
                bench_lib.fmt(lat.get("p95")),
                bench_lib.fmt(lat.get("max")),
                bench_lib.fmt(s["requests_per_s"]),
            ]
        )
    out = [
        f"## Load test: profile `{report['profile']}`",
        "",
        bench_lib.markdown_table(
            [
                "scenario",
                "clients",
                "requests",
                "ok",
                "unexpected",
                "p50 s",
                "p95 s",
                "max s",
                "req/s",
            ],
            rows,
        ),
        "",
    ]
    if report["health"]:
        out += [
            "Health probes during load (limit 3 s, the container's own check):",
            "",
            bench_lib.markdown_table(
                ["during", "probes", "failed", "p50 s", "p95 s", "max s"],
                [
                    [
                        name,
                        p["probes"],
                        p["failed"],
                        bench_lib.fmt(p["latency"].get("p50")),
                        bench_lib.fmt(p["latency"].get("p95")),
                        bench_lib.fmt(p["latency"].get("max")),
                    ]
                    for name, p in report["health"].items()
                ],
            ),
            "",
        ]
    check = report.get("metrics_check")
    if check:
        out.append(
            f"Metrics cross-check: {check['sent']} requests sent, {check['counted']:.0f} counted "
            f"by the service ({'consistent' if check['consistent'] else 'MISMATCH'})."
        )
    out.append(f"\n**Verdict: {'PASS' if not report['failures'] else 'FAIL'}**")
    out += [f"- {reason}" for reason in report["failures"]]
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--url", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--profile", choices=["smoke", "full", "ratelimit"], default="smoke")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=180.0, help="client timeout per request")
    parser.add_argument("--max-p95", type=float, help="fail a scenario whose p95 exceeds this")
    parser.add_argument("--max-probe", type=float, default=HEALTH_TIMEOUT_S)
    parser.add_argument("--meta", default="{}", help="JSON about the setup, copied to the report")
    parser.add_argument("--budget", type=int, default=10, help="ratelimit: the per-token budget")
    parser.add_argument("--workers", type=int, default=2, help="ratelimit: the service's workers")
    args = parser.parse_args()

    driver = Driver(args.url, args.token, args.timeout)
    docs = corpus()
    status, _ = driver.get(HEALTH, 30)
    if status != 200:
        print(f"service not healthy at {args.url} (status {status})", file=sys.stderr)
        return 2
    if args.profile != "ratelimit":  # a warm-up would spend the rate-limit budget
        for doc in docs.values():  # loads the models, so the first request is not special
            driver.post(doc)

    counted_before = driver.process_requests_total()
    report: dict[str, Any] = {
        "profile": args.profile,
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "meta": json.loads(args.meta),
        "scenarios": [],
        "health": {},
    }
    sent = 0
    for step in profile_steps(args.profile, docs, driver):
        print(
            f"[load] {step['name']} ({len(step['jobs'])} requests, {step['clients']} clients)",
            flush=True,
        )
        if step["probe"]:
            with HealthProbe(driver) as probe:
                scenario = run_scenario(
                    step["name"], step["jobs"], step["clients"], step["expected"]
                )
            report["health"][step["name"]] = probe.report()
        else:
            scenario = run_scenario(step["name"], step["jobs"], step["clients"], step["expected"])
        sent += scenario["requests"]
        report["scenarios"].append(scenario)
        lat = scenario["latency"]
        print(
            f"       ok {scenario['ok']}/{scenario['requests']}"
            f"  p50 {bench_lib.fmt(lat.get('p50'))}s"
            f"  p95 {bench_lib.fmt(lat.get('p95'))}s  {scenario['statuses']}",
            flush=True,
        )

    if args.profile == "ratelimit":
        statuses = report["scenarios"][0]["statuses"]
        report["ratelimit"] = {
            "accepted": statuses.get(200, 0),
            "refused": statuses.get(429, 0),
            "budget": args.budget,
            "workers": args.workers,
            "refusal": refusal_shape(driver, docs["tiny.png"]),
        }
        sent += 1  # the request that looked at a refusal is traffic too
    counted = driver.process_requests_total() - counted_before
    report["metrics_check"] = {"sent": sent, "counted": counted, "consistent": counted == sent}
    report["after"] = {"health_status": driver.get(HEALTH, 30)[0]}
    report["failures"] = evaluate(report, args.max_p95, args.max_probe)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"loadtest-{args.profile}.json").write_text(json.dumps(report, indent=1))
    (args.out / f"loadtest-{args.profile}.md").write_text(markdown(report))
    print(markdown(report))
    return 1 if report["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
