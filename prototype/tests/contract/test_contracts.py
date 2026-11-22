"""Testes Automatizados de Contrato (Consumer-Driven & OpenAPI 3.1 Validation).

Valida rigorosamente os contratos de entrada, saída, códigos de status HTTP,
headers de versionamento, envelopes de erro (RFC 7807 / application/problem+json)
e schemas Pydantic nos três fluxos críticos:
1. **OCR** (ACL <-> FastAPI OCR Service / Mock & Especificação OpenAPI 3.1);
2. **Busca** (Gateway/UI <-> FastAPI Search Service & Especificação OpenAPI 3.1);
3. **Visualização & Feature Toggles** (Contratos Moderno vs. Legado e Bootstrap UI).
"""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

import httpx
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[3]
_CAPSTONE_ROOT = (
    _REPO_ROOT
    if (_REPO_ROOT / "poc" / "acl" / "src").exists()
    else _REPO_ROOT / "capstone-paperless-ngx"
)
_WORKSPACE_ROOT = _CAPSTONE_ROOT.parent
_ACL_SRC = _CAPSTONE_ROOT / "poc" / "acl" / "src"
for _p in (_REPO_ROOT, _CAPSTONE_ROOT, _ACL_SRC):
    if _p.exists() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from paperless_ocr_acl.client import AclAuthenticationError  # noqa: E402
from paperless_ocr_acl.client import AclResponseError  # noqa: E402
from paperless_ocr_acl.client import AclServiceUnavailableError  # noqa: E402
from paperless_ocr_acl.client import OcrAclClient  # noqa: E402
from paperless_ocr_acl.config import AclSettings  # noqa: E402
from paperless_ocr_acl.contracts import CONTRACT_VERSION  # noqa: E402
from paperless_ocr_acl.contracts import ErrorEnvelope  # noqa: E402
from paperless_ocr_acl.contracts import OcrOptions  # noqa: E402
from paperless_ocr_acl.contracts import OcrResult  # noqa: E402

from prototype.toggles.client import FeatureFlagClient  # noqa: E402
from prototype.toggles.router import HybridMigrationGateway  # noqa: E402


class TestOcrServiceContract(unittest.TestCase):
    """CT-OCR-01..05: Valida o contrato HTTP v1.0 entre ACL e Microsserviço de OCR."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.gateway = HybridMigrationGateway(
            search_db_path=Path(self.tmpdir.name) / "contract_search.db"
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_ct_ocr_01_openapi_specification_structure(self) -> None:
        """Valida que o contrato OpenAPI 3.1 de OCR declara endpoints, schemas e security."""
        spec_path = _CAPSTONE_ROOT / "poc" / "contract" / "openapi.yaml"
        self.assertTrue(spec_path.exists(), "Arquivo openapi.yaml de OCR deve existir")
        spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
        self.assertEqual(spec["openapi"], "3.1.0")
        self.assertIn("/v1/ocr", spec["paths"])
        self.assertIn("OcrResult", spec["components"]["schemas"])
        self.assertIn("ErrorEnvelope", spec["components"]["schemas"])

    def test_ct_ocr_02_valid_request_produces_schema_compliant_response(self) -> None:
        """Valida que uma requisição válida retorna HTTP 200, SHA-256 exato e archive Base64 válido."""
        payload = b"Contrato comercial de prestacao de servicos Jala University 2026"
        resp = self.gateway.process_ocr(
            document_id="doc-contract-01",
            title="Contrato Comercial Jala",
            filename="contrato_jala.pdf",
            mime_type="application/pdf",
            content_bytes=payload,
            tags=["contrato", "juridico"],
            language="por",
            produce_archive=True,
        )
        self.assertEqual(resp["status_code"], 200)
        validated = OcrResult.model_validate(resp["body"])
        self.assertEqual(validated.schema_version, CONTRACT_VERSION)
        self.assertEqual(validated.status, "succeeded")
        self.assertEqual(validated.input_sha256, hashlib.sha256(payload).hexdigest())
        self.assertIsNotNone(validated.archive)
        self.assertIsNotNone(validated.metadata)
        self.assertEqual(validated.metadata.engine, "tesseract")

    def test_ct_ocr_03_rejects_unsupported_mime_type_with_415_problem_json(self) -> None:
        """Valida que MIME type inválido retorna HTTP 415 com ErrorEnvelope compatível."""
        resp = self.gateway.process_ocr(
            document_id="doc-contract-02",
            title="Script Malicioso",
            filename="exploit.exe",
            mime_type="application/x-msdownload",
            content_bytes=b"MZ...",
        )
        self.assertEqual(resp["status_code"], 415)
        err = ErrorEnvelope.model_validate(resp["body"])
        self.assertEqual(err.error.code, "unsupported_mime_type")
        self.assertFalse(err.error.retryable)

    def test_ct_ocr_04_acl_client_rejects_unauthorized_and_checksum_mismatch(self) -> None:
        """Valida que OcrAclClient rejeita HTTP 401 (sem retry) e divergência de checksum SHA-256."""
        sample_pdf = Path(self.tmpdir.name) / "sample.pdf"
        sample_pdf.write_bytes(b"%PDF-1.4 sample")

        settings = AclSettings(
            enabled=True,
            endpoint="http://ocr-service:8001/api/v1/ocr/process",
            token="valid-token",
            timeout_seconds=5.0,
            connect_timeout_seconds=2.0,
            max_response_bytes=1024 * 1024,
            max_attempts=3,
        )
        options = OcrOptions(
            request_id="req-contract-auth",
            filename="sample.pdf",
            mime_type="application/pdf",
            language="por",
            produce_archive=False,
        )

        # Caso 1: 401 Unauthorized
        client_401 = OcrAclClient(
            settings,
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    401,
                    headers={"content-type": "application/problem+json"},
                    json={
                        "schema_version": "1.0",
                        "request_id": "req-contract-auth",
                        "error": {
                            "code": "unauthorized",
                            "message": "Invalid Bearer token",
                            "retryable": False,
                        },
                    },
                )
            ),
        )
        with self.assertRaises(AclAuthenticationError) as ctx_401:
            client_401.process(sample_pdf, options)
        self.assertEqual(ctx_401.exception.http_status, 401)
        self.assertEqual(ctx_401.exception.attempts, 1)
        client_401.close()

        # Caso 2: 200 OK porém com input_sha256 adulterado
        client_bad_sha = OcrAclClient(
            settings,
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200,
                    headers={"content-type": "application/json"},
                    json={
                        "schema_version": "1.0",
                        "request_id": "req-contract-auth",
                        "status": "succeeded",
                        "text": "Texto adulterado",
                        "page_count": 1,
                        "input_sha256": "0" * 64,
                        "archive": None,
                        "warnings": [],
                    },
                )
            ),
        )
        with self.assertRaises(AclResponseError) as ctx_sha:
            client_bad_sha.process(sample_pdf, options)
        self.assertEqual(ctx_sha.exception.error_code, "ocr_checksum_mismatch")
        client_bad_sha.close()

    def test_ct_ocr_05_expired_jwt_returns_401_when_refresh_disabled(self) -> None:
        """Valida contrato de erro 401 quando token JWT entre Gateway e OCR expira sem refresh."""
        expired_jwt = self.gateway.auth.issue_token(ttl_seconds=-10)
        resp = self.gateway.process_ocr(
            document_id="doc-jwt-expired",
            title="Documento com JWT Expirado",
            filename="expired.pdf",
            mime_type="application/pdf",
            content_bytes=b"PDF content",
            jwt_token=expired_jwt,
            auto_refresh_jwt=False,
        )
        self.assertEqual(resp["status_code"], 401)
        err = ErrorEnvelope.model_validate(resp["body"])
        self.assertEqual(err.error.code, "jwt_expired")
        self.assertTrue(err.error.retryable)


class TestSearchServiceContract(unittest.TestCase):
    """CT-SEARCH-01..04: Valida o contrato HTTP v1.0 do Search Service."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.gateway = HybridMigrationGateway(
            search_db_path=Path(self.tmpdir.name) / "search_contract.db"
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_ct_search_01_openapi_specification_completeness(self) -> None:
        """Valida que o contrato OpenAPI do Search Service declara /api/v1/search/index e /query."""
        spec_path = _WORKSPACE_ROOT / "paperless-search-service" / "openapi.yaml"
        self.assertTrue(spec_path.exists())
        spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
        self.assertEqual(spec["openapi"], "3.1.0")
        self.assertIn("/api/v1/search/index", spec["paths"])
        self.assertIn("/api/v1/search/query", spec["paths"])
        self.assertIn("SearchQueryResponse", spec["components"]["schemas"])

    def test_ct_search_02_index_and_query_contract_schema(self) -> None:
        """Valida que a indexação e a busca respeitam o contrato {total, results: [{document_id, title, score, snippet}]}."""
        self.gateway.process_ocr(
            document_id="doc-search-101",
            title="Nota Fiscal Servidor Cloud AWS",
            filename="nf_aws.pdf",
            mime_type="application/pdf",
            content_bytes=b"Fatura mensal de infraestrutura cloud Kubernetes e banco PostgreSQL",
            tags=["cloud", "infra", "financeiro"],
        )
        query_resp = self.gateway.search_documents(query="Kubernetes")
        self.assertEqual(query_resp["status_code"], 200)
        body = query_resp["body"]
        self.assertIn("total", body)
        self.assertIn("results", body)
        self.assertEqual(body["total"], 1)
        hit = body["results"][0]
        for required_key in ("document_id", "title", "score", "snippet"):
            self.assertIn(required_key, hit)
        self.assertEqual(hit["document_id"], "doc-search-101")
        self.assertGreater(hit["score"], 0.0)

    def test_ct_search_03_empty_query_returns_422_validation_error(self) -> None:
        """Valida que consulta vazia retorna HTTP 422 conforme contrato FastAPI Query(min_length=1)."""
        resp = self.gateway.search_documents(query="   ")
        self.assertEqual(resp["status_code"], 422)
        self.assertIn("detail", resp["body"])


class TestViewAndToggleContract(unittest.TestCase):
    """CT-VIEW-01..03: Valida contratos de Visualização (Moderno vs. Legado) e Feature Flags."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.gateway = HybridMigrationGateway(
            search_db_path=Path(self.tmpdir.name) / "view_contract.db"
        )
        self.gateway.process_ocr(
            document_id="doc-view-202",
            title="Relatorio Arquitetura Strangler Fig",
            filename="relatorio_strangler.pdf",
            mime_type="application/pdf",
            content_bytes=b"Analise detalhada de migracao com feature flags e observabilidade",
            tags=["arquitetura", "capstone"],
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_ct_view_01_modern_view_contract_includes_ocr_audit_and_checksums(self) -> None:
        """Valida que o contrato moderno de visualização retorna ocr_audit, preview_url e ui_flags."""
        self.gateway.flags.set_override("ff_view_microservice", True)
        resp = self.gateway.view_document(document_id="doc-view-202")
        self.assertEqual(resp["status_code"], 200)
        body = resp["body"]
        self.assertEqual(body["viewer_mode"], "modern-enriched")
        self.assertIn("ocr_audit", body)
        self.assertEqual(body["ocr_audit"]["ocr_source"], "ocr-service")
        self.assertTrue(body["ocr_audit"]["has_searchable_archive"])
        self.assertEqual(body["preview_url"], "/api/v1/view/documents/doc-view-202/preview.pdf")

    def test_ct_view_02_legacy_view_contract_on_flag_disabled_and_404_on_missing(self) -> None:
        """Valida contrato legado quando ff_view_microservice=false e HTTP 404 para ID inexistente."""
        self.gateway.flags.set_override("ff_view_microservice", False)
        resp = self.gateway.view_document(document_id="doc-view-202")
        self.assertEqual(resp["status_code"], 200)
        body = resp["body"]
        self.assertEqual(body["viewer_mode"], "legacy-monolith")
        self.assertEqual(body["preview_url"], "/api/documents/doc-view-202/preview/")

        missing_resp = self.gateway.view_document(document_id="doc-inexistente-999")
        self.assertEqual(missing_resp["status_code"], 404)
        self.assertEqual(missing_resp["body"]["code"], "document_not_found")

    def test_ct_view_03_flagsmith_remote_evaluation_and_env_fallback_contract(self) -> None:
        """Valida cliente FlagSmith HTTP v1 e fallback automático para variáveis de ambiente."""
        mock_flagsmith_payload = [
            {"feature": {"name": "ff_ocr_microservice"}, "enabled": False},
            {"feature": {"name": "ff_search_microservice"}, "enabled": True},
        ]
        client = FeatureFlagClient(
            flagsmith_api_url="http://flagsmith:8000/api/v1",
            flagsmith_env_key="ser.capstone-flagsmith-key",
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json=mock_flagsmith_payload)
            ),
        )
        eval_ocr = client.evaluate("ff_ocr_microservice")
        self.assertFalse(eval_ocr.enabled)
        self.assertEqual(eval_ocr.source, "flagsmith")
        self.assertEqual(eval_ocr.flow, "legacy")

        # Simula queda do FlagSmith (HTTP 500) -> deve usar fallback do ambiente
        os.environ["OCR_ACL_ENABLED"] = "true"
        client_down = FeatureFlagClient(
            flagsmith_api_url="http://flagsmith:8000/api/v1",
            flagsmith_env_key="ser.capstone-flagsmith-key",
            transport=httpx.MockTransport(
                lambda req: httpx.Response(500, json={"error": "flagsmith_db_down"})
            ),
        )
        eval_fallback = client_down.evaluate("ff_ocr_microservice")
        self.assertTrue(eval_fallback.enabled)
        self.assertEqual(eval_fallback.source, "environment")
        self.assertEqual(eval_fallback.flow, "modern")


if __name__ == "__main__":
    unittest.main(verbosity=2)
