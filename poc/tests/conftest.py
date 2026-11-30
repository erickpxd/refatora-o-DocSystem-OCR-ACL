from __future__ import annotations

import os
import sys
import types
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MOCK_SOURCE = PROJECT_ROOT / "poc" / "ocr-mock" / "src"
SCRIPTS_SOURCE = PROJECT_ROOT / "scripts"
PAPERLESS_SOURCE = (
    Path(
        os.getenv(
            "PAPERLESS_SOURCE_DIR",
            str(PROJECT_ROOT.parent / "paperless-ngx-source-v3.2.1"),
        ),
    )
    / "src"
)

sys.path.insert(0, str(MOCK_SOURCE))
sys.path.insert(0, str(SCRIPTS_SOURCE))
sys.path.insert(0, str(PAPERLESS_SOURCE))

# Carrega apenas o contrato e o registry da cópia oficial, sem executar o
# paperless/__init__.py (que inicializaria Celery e todo o Django no teste
# unitário isolado).
paperless_package = types.ModuleType("paperless")
paperless_package.__path__ = [str(PAPERLESS_SOURCE / "paperless")]
sys.modules["paperless"] = paperless_package


@pytest.fixture(autouse=True)
def acl_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OCR_ACL_ENABLED", "true")
    monkeypatch.setenv("OCR_ACL_ENDPOINT", "http://ocr-mock.test/v1/ocr")
    monkeypatch.setenv("OCR_SERVICE_TOKEN", "unit-test-token")
    monkeypatch.setenv("OCR_ACL_TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("OCR_ACL_CONNECT_TIMEOUT_SECONDS", "0.2")
    monkeypatch.setenv("OCR_ACL_MAX_RESPONSE_BYTES", "1048576")
    monkeypatch.setenv("OCR_ACL_SCRATCH_DIR", str(tmp_path))
    monkeypatch.setenv("OCR_MOCK_MAX_UPLOAD_BYTES", "1048576")
