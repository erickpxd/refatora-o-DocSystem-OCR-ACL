"""Executor consolidado de Testes de Contrato, E2E, Rollback e Relatórios.

Executa todas as suítes em ``prototype/tests/contract`` e ``prototype/tests/e2e``,
gera relatórios estruturados em JSON, JUnit XML e Markdown em ``prototype/reports/``
e imprime um sumário executivo no terminal.
"""

from __future__ import annotations

import datetime
import json
import os
import sys
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CAPSTONE_ROOT = (
    _REPO_ROOT
    if (_REPO_ROOT / "poc" / "acl" / "src").exists()
    else _REPO_ROOT / "capstone-paperless-ngx"
)
_ACL_SRC = _CAPSTONE_ROOT / "poc" / "acl" / "src"
for _p in (_REPO_ROOT, _CAPSTONE_ROOT, _ACL_SRC):
    if _p.exists() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


class StructuredTestResult(unittest.TextTestResult):
    """Captura tempos individuais e status de cada caso de teste."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.case_records: list[dict[str, Any]] = []
        self._case_started: float = 0.0

    def startTest(self, test: unittest.TestCase) -> None:
        self._case_started = time.perf_counter()
        super().startTest(test)

    def addSuccess(self, test: unittest.TestCase) -> None:
        elapsed_ms = round((time.perf_counter() - self._case_started) * 1000, 2)
        self.case_records.append(
            {
                "id": test.id(),
                "name": test._testMethodName,
                "suite": test.__class__.__name__,
                "description": (test.shortDescription() or "").strip(),
                "status": "PASSED",
                "duration_ms": elapsed_ms,
            }
        )
        super().addSuccess(test)

    def addFailure(self, test: unittest.TestCase, err: Any) -> None:
        elapsed_ms = round((time.perf_counter() - self._case_started) * 1000, 2)
        self.case_records.append(
            {
                "id": test.id(),
                "name": test._testMethodName,
                "suite": test.__class__.__name__,
                "description": (test.shortDescription() or "").strip(),
                "status": "FAILED",
                "duration_ms": elapsed_ms,
                "error": self._exc_info_to_string(err, test),
            }
        )
        super().addFailure(test, err)

    def addError(self, test: unittest.TestCase, err: Any) -> None:
        elapsed_ms = round((time.perf_counter() - self._case_started) * 1000, 2)
        self.case_records.append(
            {
                "id": test.id(),
                "name": test._testMethodName,
                "suite": test.__class__.__name__,
                "description": (test.shortDescription() or "").strip(),
                "status": "ERROR",
                "duration_ms": elapsed_ms,
                "error": self._exc_info_to_string(err, test),
            }
        )
        super().addError(test, err)


def _write_junit_xml(records: list[dict[str, Any]], total_ms: float, output_path: Path) -> None:
    testsuite = ET.Element(
        "testsuite",
        name="PaperlessHybridMigrationSuite",
        tests=str(len(records)),
        failures=str(sum(1 for r in records if r["status"] == "FAILED")),
        errors=str(sum(1 for r in records if r["status"] == "ERROR")),
        time=f"{total_ms / 1000.0:.3f}",
    )
    for rec in records:
        tc = ET.SubElement(
            testsuite,
            "testcase",
            classname=rec["suite"],
            name=rec["name"],
            time=f"{rec['duration_ms'] / 1000.0:.4f}",
        )
        if rec["status"] in {"FAILED", "ERROR"}:
            fail_el = ET.SubElement(tc, "failure", message=rec["status"])
            fail_el.text = rec.get("error", "")

    tree = ET.ElementTree(testsuite)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(output_path, encoding="utf-8", xml_declaration=True)


def main() -> int:
    print("=" * 78)
    print(" PAPERLESS-NGX CAPSTONE — SUÍTE DE CONTRATO, E2E, OBSERVABILIDADE & ROLLBACK")
    print("=" * 78)

    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    suite.addTests(
        loader.discover(
            str(_REPO_ROOT / "prototype" / "tests" / "contract"),
            pattern="test_*.py",
            top_level_dir=str(_REPO_ROOT / "prototype" / "tests" / "contract"),
        )
    )
    suite.addTests(
        loader.discover(
            str(_REPO_ROOT / "prototype" / "tests" / "e2e"),
            pattern="test_*.py",
            top_level_dir=str(_REPO_ROOT / "prototype" / "tests" / "e2e"),
        )
    )

    started = time.perf_counter()
    runner = unittest.TextTestRunner(verbosity=2, resultclass=StructuredTestResult)
    result: StructuredTestResult = runner.run(suite)  # type: ignore[assignment]
    total_ms = round((time.perf_counter() - started) * 1000, 2)

    reports_dir = Path(os.environ.get("PROTOTYPE_REPORT_DIR", _REPO_ROOT / "prototype" / "reports"))
    reports_dir.mkdir(parents=True, exist_ok=True)

    _write_junit_xml(result.case_records, total_ms, reports_dir / "junit_report.xml")

    exec_report = {
        "executed_at": datetime.datetime.now(tz=datetime.UTC).isoformat(timespec="milliseconds"),
        "total_tests": result.testsRun,
        "passed": sum(1 for r in result.case_records if r["status"] == "PASSED"),
        "failed": len(result.failures),
        "errors": len(result.errors),
        "total_duration_ms": total_ms,
        "test_cases": result.case_records,
    }
    (reports_dir / "test_execution_report.json").write_text(
        json.dumps(exec_report, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    metrics_file = reports_dir / "observability_metrics.json"
    if metrics_file.exists():
        metrics = json.loads(metrics_file.read_text(encoding="utf-8"))
        print("\n" + "-" * 78)
        print(" RESUMO DE OBSERVABILIDADE (LATÊNCIA, TAXA DE ERRO E ROLLBACK)")
        print("-" * 78)
        for op_flow, data in metrics["by_operation_and_flow"].items():
            lat = data["latency_ms"]
            print(
                f"  • {op_flow:<32} | Reqs: {data['total_requests']:>2} | "
                f"p50: {lat['p50']:>6.2f} ms | p95: {lat['p95']:>6.2f} ms | "
                f"avg: {lat['avg']:>6.2f} ms | Erros: {data['error_rate_pct']:>5.1f}%"
            )
        print("-" * 78)
        print(f" Relatórios salvos em: {reports_dir}")
        print("=" * 78)

    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
