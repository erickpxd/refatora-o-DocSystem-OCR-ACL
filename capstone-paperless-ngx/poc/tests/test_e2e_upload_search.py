"""Lógica pura do cenário ponta a ponta (scripts/e2e_upload_search.py).

A execução real contra a stack está em scripts/test-e2e-upload-search.sh; aqui
ficam os caminhos de falha que ela precisa detectar (o teste só vale se
reprova quando o caminho está errado).
"""

from __future__ import annotations

import json
from xml.etree import ElementTree

import e2e_upload_search as e2e
import pytest


def _log(*events: dict) -> str:
    return "\n".join("worker | " + json.dumps(event) for event in events)


def _result(*, ocr: bool, search: bool) -> dict:
    return {"task_id": "T1", "ocr_acl_enabled": ocr, "search_acl_enabled": search}


OCR_OK = {"event": "acl.ocr.succeeded", "task_id": "T1", "ocr_source": "ocr-service"}
ROUTED = {"event": "search.routing.request_routed"}


def test_marker_is_a_single_routable_ascii_token_and_unique():
    markers = {e2e.make_marker() for _ in range(50)}
    assert len(markers) == 50
    assert all(m.isascii() and m.isalnum() and m.isupper() for m in markers)


@pytest.mark.parametrize("text", ["ZEE ABC\n", "zee abc", "x ZEEABC y"])
def test_content_marker_tolerates_ocr_spacing_and_case(text):
    assert e2e.content_has_marker(text, "ZEEABC")


def test_content_marker_rejects_misread_text():
    assert not e2e.content_has_marker("ZEE ABD", "ZEEABC")


def test_multipart_body_carries_file_and_boundary():
    body, ctype = e2e.encode_multipart("a.png", b"PNGDATA", "image/png")
    boundary = ctype.split("boundary=")[1]
    assert body.startswith(f"--{boundary}".encode())
    assert b'filename="a.png"' in body and b"PNGDATA" in body
    assert body.endswith(f"--{boundary}--\r\n".encode())


def test_modernized_logs_pass_when_service_ocr_and_routed_search_seen():
    problems = e2e.verify_logs(_result(ocr=True, search=True), _log(OCR_OK, ROUTED))
    assert problems == []


def test_modernized_fails_without_ocr_service_event_for_the_task():
    other = {**OCR_OK, "task_id": "OTHER"}
    problems = e2e.verify_logs(_result(ocr=True, search=True), _log(other, ROUTED))
    assert any("T1" in p for p in problems)


def test_modernized_fails_on_ocr_fallback_and_search_fallback():
    events = (
        OCR_OK,
        ROUTED,
        {"event": "acl.ocr.fallback_triggered"},
        {"event": "search.routing.fallback_triggered"},
    )
    problems = e2e.verify_logs(_result(ocr=True, search=True), _log(*events))
    assert len(problems) == 2


def test_modernized_fails_when_search_was_never_routed():
    problems = e2e.verify_logs(_result(ocr=True, search=True), _log(OCR_OK))
    assert any("roteada" in p for p in problems)


def test_legacy_logs_pass_when_no_acl_event_exists():
    assert e2e.verify_logs(_result(ocr=False, search=False), "plain text line") == []


def test_legacy_fails_if_acl_was_used():
    problems = e2e.verify_logs(_result(ocr=False, search=False), _log(OCR_OK, ROUTED))
    assert len(problems) == 2


def _mode(name, *, passed=True, problems=()):
    step = {"step": "upload", "status": "passed", "seconds": 1}
    if not passed:
        step = {**step, "status": "failed", "error": "boom"}
    return {
        "mode": name,
        "passed": passed,
        "steps": [step],
        "log_problems": list(problems),
    }


def test_report_exit_code_and_junit(tmp_path):
    (tmp_path / "mode-a.json").write_text(json.dumps(_mode("legacy")))
    (tmp_path / "mode-b.json").write_text(json.dumps(_mode("modernized")))
    assert e2e.cmd_report(tmp_path) == 0
    suite = ElementTree.parse(tmp_path / "junit.xml").getroot()
    assert suite.get("failures") == "0"
    assert json.loads((tmp_path / "summary.json").read_text())["passed"] is True


def test_report_fails_when_a_step_fails(tmp_path):
    (tmp_path / "mode-a.json").write_text(json.dumps(_mode("legacy", passed=False)))
    assert e2e.cmd_report(tmp_path) == 1
    assert ElementTree.parse(tmp_path / "junit.xml").getroot().get("failures") == "1"


def test_report_fails_when_only_the_log_check_fails(tmp_path):
    (tmp_path / "mode-a.json").write_text(
        json.dumps(_mode("modernized", problems=["x"]))
    )
    assert e2e.cmd_report(tmp_path) == 1


def test_report_fails_without_any_result(tmp_path):
    assert e2e.cmd_report(tmp_path) == 1
