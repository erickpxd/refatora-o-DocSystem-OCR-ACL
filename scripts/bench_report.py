#!/usr/bin/env python3
"""Environment capture and Markdown tables for the A/B benchmark (host side, stdlib only).

    python3 scripts/bench_report.py env OUT_DIR --service-image IMG --paperless-image IMG ...
    python3 scripts/bench_report.py report OUT_DIR > tables.md

``env`` records where and with what the numbers were taken (hardware, kernel, Docker,
image ids and tool versions, git commits, date). ``report`` turns the JSON files that
``bench_run.py`` wrote into the tables of docs/BENCHMARK.md.
"""

from __future__ import annotations

import argparse
import datetime
import json
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench_lib  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


# -- environment -------------------------------------------------------------------------------


def sh(*command: str) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (done.stdout or "").strip()


def image_info(image: str, probes: dict[str, str]) -> dict[str, Any]:
    inspect = json.loads(sh("docker", "image", "inspect", image) or "[]")
    info: dict[str, Any] = {"image": image}
    if inspect:
        info["id"] = inspect[0]["Id"].split(":")[-1][:12]
        info["created"] = inspect[0]["Created"][:19]
        info["tags"] = inspect[0].get("RepoTags", [])
    for name, command in probes.items():
        info[name] = sh("docker", "run", "--rm", "--entrypoint", "sh", image, "-c", command)
    return info


def collect_environment(args: argparse.Namespace) -> dict[str, Any]:
    cpuinfo = Path("/proc/cpuinfo").read_text() if Path("/proc/cpuinfo").exists() else ""
    model = re.search(r"model name\s*:\s*(.+)", cpuinfo)
    meminfo = Path("/proc/meminfo").read_text() if Path("/proc/meminfo").exists() else ""
    mem = re.search(r"MemTotal:\s+(\d+) kB", meminfo)
    capstone = ROOT.parent / "capstone-paperless-ngx"
    return {
        "date_utc": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "host": {
            "cpu": model.group(1) if model else platform.processor(),
            "logical_cpus": int(cpuinfo.count("processor\t:")) or None,
            "memory_gib": round(int(mem.group(1)) / 2**20, 1) if mem else None,
            "kernel": platform.release(),
            "os": platform.platform(),
            "docker": sh("docker", "version", "--format", "{{.Server.Version}}"),
        },
        "git": {
            "ocr_service": sh("git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"),
            "ocr_service_dirty": bool(sh("git", "-C", str(ROOT), "status", "--porcelain")),
            "capstone": sh("git", "-C", str(capstone), "rev-parse", "--short", "HEAD")
            if capstone.exists()
            else None,
        },
        "service_image": image_info(
            args.service_image,
            {
                "tesseract": "tesseract --version 2>&1 | head -1",
                "python": "python --version",
                "languages": "tesseract --list-langs 2>&1 | tail -n +2 | tr '\\n' ' '",
            },
        ),
        "paperless_image": image_info(
            args.paperless_image,
            {
                "tesseract": "tesseract --version 2>&1 | head -1",
                "ocrmypdf": "ocrmypdf --version",
                "ghostscript": "gs --version",
                "unpaper": "unpaper --version 2>&1 | head -1",
                "python": "python --version",
            },
        ),
        "settings": {
            "cpus_per_container": args.cpus,
            "cpus_scale_phase": args.cpus_scale,
            "language": args.language,
        },
    }


# -- loading -----------------------------------------------------------------------------------


def load(out: Path) -> dict[str, dict[str, Any]]:
    """label -> payload; ``-quality`` and ``-a4`` parts of a run are merged, shards joined."""
    payloads: dict[str, dict[str, Any]] = {}
    for path in sorted(out.glob("*.json")):
        if path.name in {"environment.json"} or path.name.endswith("service-resources.json"):
            continue
        payload = json.loads(path.read_text())
        label = re.sub(r"\.shard\d+of\d+$", "", path.stem)
        resources = out / f"{label}.service-resources.json"
        if resources.exists():
            payload["service_resources"] = json.loads(resources.read_text())
        key = re.sub(r"-(quality|a4)$", "", label)
        merged = payloads.setdefault(key, {"parts": []})
        merged["parts"].append(payload)
    return payloads


def docs_of(run: dict[str, Any]) -> dict[str, Any]:
    docs: dict[str, Any] = {}
    for part in run["parts"]:
        docs.update(part.get("docs", {}))
    return docs


def ok_latencies(doc: dict[str, Any]) -> list[float]:
    return [r["latency_s"] for r in doc["runs"] if r["ok"]]


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


# -- tables ------------------------------------------------------------------------------------


def latency_tables(runs: dict[str, dict[str, Any]]) -> str:
    targets = [t for t in ("legacy", "acl", "service") if f"e1-{t}" in runs]
    if not targets:
        return ""
    docs = {t: docs_of(runs[f"e1-{t}"]) for t in targets}
    names = list(next(iter(docs.values())))
    header = ["document", "pages"]
    for target in targets:
        header += [f"{target} p50 s", f"{target} p95 s", f"{target} ok", f"{target} F1"]
    rows = []
    for name in names:
        row: list[object] = [f"`{name}`", docs[targets[0]][name]["pages"]]
        for target in targets:
            doc = docs[target].get(name)
            if not doc:
                row += ["", "", "", ""]
                continue
            lat = ok_latencies(doc)
            f1 = mean([r["words_f1"] for r in doc["runs"] if r["ok"] and "words_f1" in r])
            ok = f"{len(lat)}/{len(doc['runs'])}"
            row += [
                bench_lib.fmt(bench_lib.percentile(lat, 50)) if lat else "fail",
                bench_lib.fmt(bench_lib.percentile(lat, 95)) if lat else "fail",
                ok,
                bench_lib.fmt(f1, 1),
            ]
        rows.append(row)
    out = ["### Per document (sequential, warm)", "", bench_lib.markdown_table(header, rows), ""]

    summary_rows = []
    for target in targets:
        d = docs[target]
        attempts = ok_runs = 0
        pages_ok = latency_all = 0.0
        conf: list[float] = []
        f1s: list[float] = []
        for doc in d.values():
            for r in doc["runs"]:
                attempts += 1
                latency_all += r["latency_s"]  # a run that fails still took this long
                if r["ok"]:
                    ok_runs += 1
                    pages_ok += doc["pages"]
                    f1s.append(r.get("words_f1", 0.0))
                    if r.get("mean_confidence") is not None:
                        conf.append(r["mean_confidence"])
        a4 = {n: v for n, v in d.items() if n.startswith("a4-")}
        a4_pages = sum(v["pages"] * len(ok_latencies(v)) for v in a4.values())
        a4_time = sum(r["latency_s"] for v in a4.values() for r in v["runs"])
        cpu = _cpu_seconds(runs[f"e1-{target}"], target)
        pages_attempted = sum(v["pages"] * (len(v["runs"]) + 1) for v in d.values())
        summary_rows.append(
            [
                target,
                f"{ok_runs}/{attempts}",
                bench_lib.fmt(100 * ok_runs / attempts if attempts else None, 0, " %"),
                bench_lib.fmt(pages_ok / latency_all if latency_all else None, 2),
                bench_lib.fmt(a4_pages / a4_time if a4_time else None, 2),
                bench_lib.fmt(mean(f1s), 1),
                bench_lib.fmt(mean(conf), 1) if conf else "n/a (not exposed)",
                bench_lib.fmt(cpu / pages_attempted if cpu is not None else None, 2),
                _memory(runs[f"e1-{target}"], target),
            ]
        )
    out += [
        "### Summary",
        "",
        bench_lib.markdown_table(
            [
                "path",
                "runs ok",
                "success",
                "pages/s (all docs)",
                "pages/s (A4 tier)",
                "word F1",
                "mean_confidence",
                "CPU-s per page",
                "peak memory",
            ],
            summary_rows,
        ),
        "",
    ]
    return "\n".join(out)


def _cpu_seconds(run: dict[str, Any], target: str) -> float | None:
    """CPU the path burned: the service container for the remote paths, the runner for legacy."""
    total = 0.0
    seen = False
    for part in run["parts"]:
        if target == "legacy":
            value = part.get("resources", {}).get("cpu_seconds")
        else:
            value = part.get("service_resources", {}).get("cpu_seconds")
        if value is not None:
            total += value
            seen = True
    return total if seen else None


def _memory(run: dict[str, Any], target: str) -> str:
    peaks = []
    for part in run["parts"]:
        source = (
            part.get("resources", {}) if target == "legacy" else part.get("service_resources", {})
        )
        if source.get("memory_peak_mib"):
            peaks.append(source["memory_peak_mib"])
    return bench_lib.fmt(max(peaks), 0, " MiB") if peaks else "n/a"


def throughput_table(runs: dict[str, dict[str, Any]]) -> str:
    rows = []
    for key in sorted(runs):
        if not key.startswith("e2-"):
            continue
        parts = [p["throughput"] for p in runs[key]["parts"] if "throughput" in p]
        if not parts:
            continue
        wall = max(p["ended_epoch"] for p in parts) - min(p["started_epoch"] for p in parts)
        pages = sum(p["pages"] for p in parts)
        failed = sum(p["failed"] for p in parts)
        latencies: list[float] = []
        for p in parts:
            lat = p["latency"]
            if lat:
                latencies.append(lat["p50"])
        p95 = max((p["latency"].get("p95", 0) for p in parts if p["latency"]), default=None)
        clients = sum(p["clients"] for p in parts)
        cpu = None
        mem = "n/a"
        for part in runs[key]["parts"]:
            if "service_resources" in part:
                # CPU of the container that did the OCR over the whole run. It also covers
                # the warm-up pass, which processes each distinct document once: one batch,
                # half of the measured pages (the batch is run twice). Count those pages too.
                cpu = part["service_resources"]["cpu_seconds"]
                mem = bench_lib.fmt(part["service_resources"]["memory_peak_mib"], 0, " MiB")
        pages_for_cpu = pages * 1.5
        rows.append(
            [
                key.removeprefix("e2-"),
                clients,
                f"{pages}",
                bench_lib.fmt(wall, 1),
                bench_lib.fmt(pages / wall if wall else None, 2),
                bench_lib.fmt(mean(latencies), 1),
                bench_lib.fmt(p95, 1),
                failed,
                bench_lib.fmt(cpu / pages_for_cpu if cpu and pages_for_cpu else None, 2),
                mem,
            ]
        )
    if not rows:
        return ""
    return "\n".join(
        [
            bench_lib.markdown_table(
                [
                    "config",
                    "concurrent",
                    "pages",
                    "wall s",
                    "pages/s",
                    "latency p50 s",
                    "latency p95 s",
                    "failed",
                    "CPU-s per page",
                    "peak memory",
                ],
                rows,
            ),
            "",
        ]
    )


def settings_table(runs: dict[str, dict[str, Any]]) -> str:
    wanted = {
        "a4-eng.png": "A4 PNG",
        "a4-eng-scan-1p.pdf": "1-page scan",
        "a4-por-scan-5p.pdf": "5-page scan",
    }
    rows = []
    for key in sorted(runs, key=lambda k: (k != "e3-default", k)):
        if not key.startswith("e3-"):
            continue
        docs = docs_of(runs[key])
        row: list[object] = [key.removeprefix("e3-")]
        for name in wanted:
            doc = docs.get(name)
            lat = ok_latencies(doc) if doc else []
            row.append(bench_lib.fmt(bench_lib.percentile(lat, 50), 1) if lat else "fail")
        quality = [d for n, d in docs.items() if n in QUALITY_NAMES]
        f1 = mean(
            [r["words_f1"] for d in quality for r in d["runs"] if r["ok"] and "words_f1" in r]
        )
        conf = mean(
            [
                r["mean_confidence"]
                for d in quality
                for r in d["runs"]
                if r["ok"] and r.get("mean_confidence") is not None
            ]
        )
        a4_f1 = [
            r["words_f1"]
            for n, d in docs.items()
            if n.startswith("a4-")
            for r in d["runs"]
            if r["ok"] and "words_f1" in r
        ]
        row += [
            bench_lib.fmt(f1, 1),
            bench_lib.fmt(conf, 1),
            bench_lib.fmt(min(a4_f1), 1) if a4_f1 else "n/a",
        ]
        rows.append(row)
    if not rows:
        return ""
    header = [
        "variant",
        *[f"{label} p50 s" for label in wanted.values()],
        "quality tier F1",
        "quality tier conf",
        "A4 docs F1 (worst)",
    ]
    return bench_lib.markdown_table(header, rows) + "\n"


QUALITY_NAMES = {
    "clean-eng.png",
    "clean-por.png",
    "skewed-eng.png",
    "lowres-por.png",
    "noisy-eng.jpg",
    "multicolumn-eng.png",
    "native-text.pdf",
    "multiframe.tiff",
}


def quality_by_document(runs: dict[str, dict[str, Any]]) -> str:
    targets = [t for t in ("legacy", "service") if f"e1-{t}" in runs]
    if not targets:
        return ""
    docs = {t: docs_of(runs[f"e1-{t}"]) for t in targets}
    rows = []
    for name in sorted(QUALITY_NAMES):
        row: list[object] = [f"`{name}`"]
        for target in targets:
            doc = docs[target].get(name)
            good = [r for r in doc["runs"] if r["ok"]] if doc else []
            f1 = mean([r["words_f1"] for r in good])
            order = [r["order_sim"] for r in good if r.get("order_sim") is not None]
            conf = [r["mean_confidence"] for r in good if r.get("mean_confidence") is not None]
            row += [bench_lib.fmt(f1, 1), bench_lib.fmt(mean(order), 1)]
            if target == "service":
                row.append(bench_lib.fmt(mean(conf), 1))
        rows.append(row)
    header = ["document"]
    for target in targets:
        header += [f"{target} F1", f"{target} order"]
        if target == "service":
            header.append("service conf")
    return bench_lib.markdown_table(header, rows) + "\n"


def report(out: Path) -> str:
    runs = load(out)
    environment = out / "environment.json"
    sections: list[str] = []
    if environment.exists():
        sections += [
            "## Environment (raw)",
            "",
            "```json",
            environment.read_text().strip(),
            "```",
            "",
        ]
    for title, body in (
        ("Latency, quality and resources (E1)", latency_tables(runs)),
        ("Quality tier by document (E1)", quality_by_document(runs)),
        ("Throughput and workers (E2)", throughput_table(runs)),
        ("Settings on the service (E3)", settings_table(runs)),
    ):
        if body:
            sections += [f"## {title}", "", body]
    return "\n".join(sections)


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    env = sub.add_parser("env")
    env.add_argument("out", type=Path)
    env.add_argument("--service-image", required=True)
    env.add_argument("--paperless-image", required=True)
    env.add_argument("--cpus", default="2")
    env.add_argument("--cpus-scale", default="4")
    env.add_argument("--language", default="por+eng")
    rep = sub.add_parser("report")
    rep.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.command == "env":
        (args.out / "environment.json").write_text(
            json.dumps(collect_environment(args), indent=1), encoding="utf-8"
        )
    else:
        print(report(args.out))


if __name__ == "__main__":
    main()
