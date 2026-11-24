"""End to end: the monolith's real ACL client against this service's real container.

``capstone-paperless-ngx/poc/tests/test_acl_ocr_service_interop.py`` already covers the
contract (success, bad token, oversize, 415, 422, corrupt PDF, retryable 500). These are the
scenarios it does not have, the ones that only exist because of how the two repositories are
used together:

* the request id the ACL generates is the key that finds the request in the service's logs;
* the ACL retries a rate-limited request, then reports the service unavailable;
* a scanned PDF and a multi-frame TIFF come back read, and fit the ACL's strict response model;
* several ACL clients at once (the monolith's Celery workers) all get their answers;
* the ACL's strict ``OcrResult`` accepts everything the service answers.

Run by ``scripts/e2e.sh`` (``make e2e``), which starts the containers and exports:

    E2E_URL, E2E_TOKEN, E2E_LOG              the service, default settings
    E2E_RL_URL, E2E_RL_TOKEN, E2E_RL_LOG     a service with one worker and a budget of
    E2E_RL_BUDGET                            that many requests per token

``*_LOG`` is where the service writes its JSON log: ``container:<name>`` (read with
``docker logs``) or ``file:<path>`` (a service started as a plain process).

Without them every test is skipped, so ``pytest`` here never needs the sibling repository.
"""

from __future__ import annotations

import base64
import concurrent.futures
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))

URL = os.getenv("E2E_URL", "").rstrip("/")
TOKEN = os.getenv("E2E_TOKEN", "")
LOG = os.getenv("E2E_LOG", "")
RL_URL = os.getenv("E2E_RL_URL", "").rstrip("/")
RL_TOKEN = os.getenv("E2E_RL_TOKEN", "")
RL_LOG = os.getenv("E2E_RL_LOG", "")
RL_BUDGET = int(os.getenv("E2E_RL_BUDGET", "3"))

pytestmark = pytest.mark.skipif(
    not (URL and TOKEN and LOG), reason="run scripts/e2e.sh: it starts the service"
)

# Imported after the skip decision so a bare `pytest` without the ACL installed still collects.
acl = pytest.importorskip("paperless_ocr_acl.client")
from paperless_ocr_acl.config import AclSettings  # noqa: E402
from paperless_ocr_acl.contracts import OcrOptions  # noqa: E402
from paperless_ocr_acl.contracts import OcrResult  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "ocr"


def make_client(
    monkeypatch: pytest.MonkeyPatch, base: str, token: str, *, attempts: int = 3
) -> Any:
    monkeypatch.setenv("OCR_ACL_ENDPOINT", f"{base}/api/v1/ocr/process")
    monkeypatch.setenv("OCR_SERVICE_TOKEN", token)
    monkeypatch.setenv("OCR_ACL_TIMEOUT_SECONDS", "90")
    monkeypatch.setenv("OCR_ACL_CONNECT_TIMEOUT_SECONDS", "5")
    monkeypatch.setenv("OCR_ACL_MAX_RESPONSE_BYTES", "33554432")
    monkeypatch.setenv("OCR_ACL_MAX_ATTEMPTS", str(attempts))
    monkeypatch.setenv("OCR_ACL_RETRY_BACKOFF_SECONDS", "0.01")
    return acl.OcrAclClient(AclSettings.from_env())


def options(request_id: str, name: str, mime: str, language: str = "eng") -> Any:
    return OcrOptions(
        request_id=request_id,
        filename=name,
        mime_type=mime,
        language=language,
        produce_archive=True,
    )


def write(tmp_path: Path, name: str, content: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(content)
    return path


def service_log(source: str) -> list[dict[str, Any]]:
    """The service's JSON log lines, from ``container:<name>`` or ``file:<path>``."""
    kind, _, name = source.partition(":")
    if kind == "container":
        done = subprocess.run(
            ["docker", "logs", name], capture_output=True, text=True, check=True, timeout=60
        )
        text = done.stdout + done.stderr
    elif kind == "file":
        text = Path(name).read_text(encoding="utf-8", errors="replace")
    else:
        raise ValueError(f"unknown log source {source!r}")
    events = []
    for line in text.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


def wait_for_log(source: str, predicate: Any, seconds: float = 10.0) -> list[dict[str, Any]]:
    deadline = time.monotonic() + seconds
    while True:
        found = [e for e in service_log(source) if predicate(e)]
        if found or time.monotonic() > deadline:
            return found
        time.sleep(0.3)


@pytest.fixture(scope="module")
def png() -> bytes:
    from documents import ocr_png

    return ocr_png("HELLO OCR TEST")


# -- correlation across the two repositories -------------------------------------------------


def test_the_acl_request_id_finds_the_request_in_the_service_log(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, png: bytes
) -> None:
    request_id = f"e2e-{uuid.uuid4()}"
    client = make_client(monkeypatch, URL, TOKEN)

    result = client.process(
        write(tmp_path, "a.png", png), options(request_id, "a.png", "image/png")
    )

    assert result.request_id == request_id and "HELLO" in result.text.upper()
    access = wait_for_log(
        LOG, lambda e: e.get("event") == "http.access" and e.get("request_id") == request_id
    )
    assert len(access) == 1
    assert (access[0]["method"], access[0]["path"], access[0]["http_status"]) == (
        "POST",
        "/api/v1/ocr/process",
        200,
    )
    assert access[0]["token_fp"] and TOKEN not in json.dumps(
        access
    )  # a fingerprint, never the secret
    done = wait_for_log(
        LOG,
        lambda e: (
            str(e.get("event", "")).startswith("ocr.request.succeeded")
            and e.get("trace_id") == request_id
        ),
    )
    assert done and done[0]["document_type"] == "image/png"


# -- documents the interop suite does not send --------------------------------------------------


def test_a_scanned_pdf_is_rendered_read_and_returns_a_valid_archive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from documents import scanned_pdf

    client = make_client(monkeypatch, URL, TOKEN)

    result = client.process(
        write(tmp_path, "scan.pdf", scanned_pdf("HELLO OCR TEST")),
        options(f"e2e-{uuid.uuid4()}", "scan.pdf", "application/pdf"),
    )

    assert isinstance(result, OcrResult) and "HELLO" in result.text.upper()
    assert result.metadata is not None and result.metadata.engine == "tesseract"
    assert result.archive is not None
    pdf = base64.b64decode(result.archive.content_base64)
    assert pdf.startswith(b"%PDF") and hashlib.sha256(pdf).hexdigest() == result.archive.sha256


def test_a_multi_frame_tiff_comes_back_page_by_page(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client = make_client(monkeypatch, URL, TOKEN)
    content = (FIXTURES / "multiframe.tiff").read_bytes()

    result = client.process(
        write(tmp_path, "pages.tiff", content),
        options(f"e2e-{uuid.uuid4()}", "pages.tiff", "image/tiff", "por+eng"),
    )

    assert result.page_count == 3
    assert result.metadata is not None and [p.page for p in result.metadata.pages] == [1, 2, 3]
    assert "quarterly report" in result.text and "relatório trimestral" in result.text


def test_a_language_the_service_lacks_is_a_warning_the_acl_passes_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, png: bytes
) -> None:
    client = make_client(monkeypatch, URL, TOKEN)

    result = client.process(
        write(tmp_path, "a.png", png),
        options(f"e2e-{uuid.uuid4()}", "a.png", "image/png", "klingon"),
    )

    assert result.warnings == ["Idioma(s) 'klingon' não instalados; usando 'por'."]


# -- several ACL clients at once ------------------------------------------------------------------


def test_concurrent_acl_clients_all_get_their_own_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, png: bytes
) -> None:
    """The monolith's Celery workers upload in parallel; no answer may reach the wrong caller."""
    document = write(tmp_path, "a.png", png)
    ids = [f"e2e-{uuid.uuid4()}" for _ in range(12)]

    def call(request_id: str) -> tuple[str, str]:
        client = make_client(monkeypatch, URL, TOKEN)
        try:
            result = client.process(document, options(request_id, "a.png", "image/png"))
            return request_id, result.request_id
        finally:
            client.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        answers = list(pool.map(call, ids))

    assert all(sent == received for sent, received in answers)
    logged = {
        e["request_id"]
        for e in wait_for_log(LOG, lambda e: e.get("event") == "http.access", seconds=15)
        if e.get("http_status") == 200
    }
    assert set(ids) <= logged  # and the service saw every one of them


# -- the rate limit as the ACL experiences it ----------------------------------------------------


@pytest.mark.skipif(not (RL_URL and RL_TOKEN), reason="no rate-limited service")
def test_a_rate_limited_request_is_retried_then_reported_unavailable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, png: bytes
) -> None:
    document = write(tmp_path, "a.png", png)
    client = make_client(monkeypatch, RL_URL, RL_TOKEN, attempts=3)
    for number in range(RL_BUDGET):  # spend the whole budget with real documents
        result = client.process(document, options(f"e2e-rl-{number}", "a.png", "image/png"))
        assert result.request_id == f"e2e-rl-{number}"

    refused_id = f"e2e-refused-{uuid.uuid4()}"
    with pytest.raises(acl.AclServiceUnavailableError) as raised:
        client.process(document, options(refused_id, "a.png", "image/png"))

    assert raised.value.http_status == 429 and raised.value.attempts == 3  # retried, then gave up
    assert raised.value.retryable is True
    audit = wait_for_log(
        RL_LOG,
        lambda e: e.get("event") == "audit.rate_limited" and e.get("request_id") == refused_id,
    )
    assert len(audit) == 3  # one audit event per refused attempt, all under the same id
    assert audit[0]["token_fp"] and RL_TOKEN not in json.dumps(audit)
