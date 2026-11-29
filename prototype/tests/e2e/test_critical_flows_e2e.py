"""Suíte de Testes E2E (Ponta a Ponta) — Fluxos Críticos, Armadilhas e Rollback.

Cobre de ponta a ponta os três fluxos críticos exigidos na Atividade #2:
1. **OCR** (Upload, extração de texto e geração de archive PDF/A via ACL + FastAPI);
2. **Busca** (Indexação e recuperação textual no Search Service FastAPI/SQLite);
3. **Visualização** (Recuperação de documento, metadados de confiança OCR, checksums e UI toggles).

Também exercita e coleta métricas reais dos 4 cenários de armadilhas e rollback:
- **E2E-01**: Pipeline completo no fluxo moderno (Toggles ``ON``: OCR -> Busca -> Visualização);
- **E2E-02**: Expiração de sessão/JWT entre Frontend, Gateway e Microsserviços (falha 401 vs. auto-refresh);
- **E2E-03**: Inconsistência de dados indexados (Eventual Consistency / atraso de indexação) e autocura por Reconciliação Anti-Entropia;
- **E2E-04**: Degradação do microsserviço de OCR (HTTP 503) com Circuit-Breaker/Fallback automático para o Tesseract legado;
- **E2E-05**: Ensaio Completo de Rollback Operacional via Feature Toggles (Comutação de ``modern`` para ``legacy`` no Backend e Frontend, validação de zero perda de dados e métricas comparativas).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
_CAPSTONE_ROOT = (
    _REPO_ROOT
    if (_REPO_ROOT / "poc" / "acl" / "src").exists()
    else _REPO_ROOT / "capstone-paperless-ngx"
)
_ACL_SRC = _CAPSTONE_ROOT / "poc" / "acl" / "src"
for _p in (_REPO_ROOT, _CAPSTONE_ROOT, _ACL_SRC):
    if _p.exists() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from prototype.observability import ObservabilityRecorder  # noqa: E402
from prototype.toggles.client import FeatureFlagClient  # noqa: E402
from prototype.toggles.frontend_toggle import FrontendFeatureToggleController  # noqa: E402
from prototype.toggles.router import HybridMigrationGateway  # noqa: E402


SHARED_RECORDER = ObservabilityRecorder()
SHARED_FLAG_CLIENT = FeatureFlagClient()


class TestCriticalFlowsAndRollbackE2E(unittest.TestCase):
    """Executa a suíte E2E completa nos fluxos de OCR, Busca e Visualização."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.gateway = HybridMigrationGateway(
            flag_client=SHARED_FLAG_CLIENT,
            recorder=SHARED_RECORDER,
            search_db_path=Path(cls.tmpdir.name) / "e2e_hybrid_search.db",
        )
        cls.frontend_ui = FrontendFeatureToggleController(SHARED_FLAG_CLIENT)

    @classmethod
    def tearDownClass(cls) -> None:
        reports_dir = Path(
            os.environ.get("PROTOTYPE_REPORT_DIR", _REPO_ROOT / "prototype" / "reports")
        )
        reports_dir.mkdir(parents=True, exist_ok=True)
        SHARED_RECORDER.export_jsonl(reports_dir / "structured_logs.jsonl")
        summary = SHARED_RECORDER.summarize()
        summary["flag_audit_history"] = SHARED_FLAG_CLIENT.audit_history()
        (reports_dir / "observability_metrics.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        cls.tmpdir.cleanup()

    def setUp(self) -> None:
        self.gateway.flags.clear_overrides()
        self.gateway.simulate_ocr_service_fault = False
        self.gateway.simulate_index_delay_skip = False

    def test_e2e_01_modern_flow_ocr_search_and_view_pipeline(self) -> None:
        """E2E-01: Fluxo moderno completo (Toggles ON) cobrindo OCR -> Busca -> Visualização."""
        corpus = [
            (
                "doc-e2e-101",
                "Nota Fiscal Servicos Cloud Outubro 2026",
                "nf_cloud_out2026.pdf",
                "application/pdf",
                b"Fatura de servicos cloud computing clusters Kubernetes e storage S3",
                ["financeiro", "cloud", "2026"],
            ),
            (
                "doc-e2e-102",
                "Contrato Locacao Sede Corporativa",
                "contrato_sede.pdf",
                "application/pdf",
                b"Instrumento particular de locacao comercial situado na Avenida Paulista",
                ["juridico", "contrato", "imobiliario"],
            ),
            (
                "doc-e2e-103",
                "Laudo Tecnico Arquitetura Microsservicos",
                "laudo_arquitetura.png",
                "image/png",
                b"Relatorio de migracao Strangler Fig Paperless-ngx com FastAPI e FlagSmith",
                ["engenharia", "arquitetura", "fastapi"],
            ),
            (
                "doc-e2e-104",
                "Comprovante Pagamento Energia Eletrica",
                "energia_nov2026.pdf",
                "application/pdf",
                b"Conta de energia eletrica consumo mensal kWh instalacao industrial",
                ["utilidades", "financeiro"],
            ),
            (
                "doc-e2e-105",
                "Ata Reuniao Sprint Capstone Jala University",
                "ata_capstone.pdf",
                "application/pdf",
                b"Definicao de feature toggles testes E2E observabilidade e ensaio de rollback",
                ["capstone", "jala", "sprint"],
            ),
        ]

        # 1. Etapa OCR (Microsserviço FastAPI ativo)
        for doc_id, title, fname, mime, raw_bytes, tags in corpus:
            ocr_res = self.gateway.process_ocr(
                document_id=doc_id,
                title=title,
                filename=fname,
                mime_type=mime,
                content_bytes=raw_bytes,
                tags=tags,
                phase="modern_active",
            )
            self.assertEqual(ocr_res["status_code"], 200)
            self.assertEqual(ocr_res["ocr_source"], "ocr-service")
            self.assertEqual(ocr_res["flow"], "modern")

        # 2. Etapa Busca (Microsserviço FastAPI Search ativo)
        search_res = self.gateway.search_documents(
            query="FlagSmith",
            phase="modern_active",
        )
        self.assertEqual(search_res["status_code"], 200)
        self.assertEqual(search_res["flow"], "modern")
        self.assertGreaterEqual(search_res["body"]["total"], 1)
        self.assertEqual(search_res["body"]["results"][0]["document_id"], "doc-e2e-103")
        self.assertEqual(
            search_res["body"]["results"][0]["search_backend"],
            "search-service-fastapi",
        )

        # 3. Etapa Visualização (Visualizador Moderno Enriquecido ativo)
        view_res = self.gateway.view_document(
            document_id="doc-e2e-103",
            phase="modern_active",
        )
        self.assertEqual(view_res["status_code"], 200)
        self.assertEqual(view_res["flow"], "modern")
        self.assertEqual(view_res["body"]["viewer_mode"], "modern-enriched")
        self.assertEqual(view_res["body"]["ocr_audit"]["ocr_source"], "ocr-service")
        self.assertAlmostEqual(view_res["body"]["ocr_audit"]["mean_confidence"], 96.4)

        # Verifica estado sincronizado no Frontend
        ui_state = self.frontend_ui.get_ui_state(user_id="sunamita.santana")
        self.assertFalse(ui_state["banners"]["rollback_active"])
        self.assertEqual(ui_state["active_routes"]["ocr_upload_endpoint"], "/api/v1/ocr/process")

    def test_e2e_02_trap_jwt_session_expiration_and_auto_refresh_mitigation(self) -> None:
        """E2E-02: Armadilha de Expiração de Sessão/JWT em processamento distribuído e mitigação."""
        expired_token = self.gateway.auth.issue_token(user_id="erick.monteiro", ttl_seconds=-30)

        # Sem auto-refresh: falha com HTTP 401 (jwt_expired)
        fail_res = self.gateway.process_ocr(
            document_id="doc-e2e-jwt-fail",
            title="Documento Bloqueado por JWT Expirado",
            filename="jwt_fail.pdf",
            mime_type="application/pdf",
            content_bytes=b"Conteudo nao processado por token expirado",
            jwt_token=expired_token,
            auto_refresh_jwt=False,
            phase="degraded_fault",
        )
        self.assertEqual(fail_res["status_code"], 401)
        self.assertEqual(fail_res["body"]["error"]["code"], "jwt_expired")

        # Com mitigação de auto-refresh na ACL/Gateway: renova o JWT transparente e conclui o OCR
        ok_res = self.gateway.process_ocr(
            document_id="doc-e2e-jwt-recovered",
            title="Documento Recuperado com Refresh Token",
            filename="jwt_ok.pdf",
            mime_type="application/pdf",
            content_bytes=b"Conteudo processado apos renovacao automatica do JWT pela ACL",
            jwt_token=expired_token,
            auto_refresh_jwt=True,
            phase="recovery",
        )
        self.assertEqual(ok_res["status_code"], 200)
        self.assertEqual(ok_res["ocr_source"], "ocr-service")

    def test_e2e_03_trap_index_inconsistency_and_anti_entropy_reconciliation(self) -> None:
        """E2E-03: Armadilha de Inconsistência Eventual de Índice e Reconciliação Anti-Entropia."""
        # Simula perda/atraso de evento na fila de indexação após o OCR persistir no PostgreSQL
        self.gateway.simulate_index_delay_skip = True
        ocr_res = self.gateway.process_ocr(
            document_id="doc-e2e-unindexed-301",
            title="Relatorio Financeiro Confidencial Q4",
            filename="relatorio_q4.pdf",
            mime_type="application/pdf",
            content_bytes=b"Balanco patrimonial trimestral auditado",
            tags=["auditoria", "q4"],
            phase="degraded_fault",
        )
        self.assertEqual(ocr_res["status_code"], 200)

        # Enquanto o evento atrasa: Visualização por ID funciona (lê do banco fonte), mas Busca no Search Service retorna 0
        view_before = self.gateway.view_document(
            document_id="doc-e2e-unindexed-301",
            phase="degraded_fault",
        )
        self.assertEqual(view_before["status_code"], 200)

        search_before = self.gateway.search_documents(
            query="trimestral",
            phase="degraded_fault",
        )
        self.assertEqual(search_before["body"]["total"], 0)

        # Executa o Reconciliador Anti-Entropia (compara versão do Monólito vs. Search Service)
        self.gateway.simulate_index_delay_skip = False
        reconcile_res = self.gateway.reconcile_search_index(phase="recovery")
        self.assertEqual(reconcile_res["status_code"], 200)
        self.assertIn("doc-e2e-unindexed-301", reconcile_res["reconciled_missing"])

        # Após reconciliação: documento imediatamente localizável no Search Service
        search_after = self.gateway.search_documents(
            query="trimestral",
            phase="recovery",
        )
        self.assertEqual(search_after["body"]["total"], 1)
        self.assertEqual(
            search_after["body"]["results"][0]["document_id"],
            "doc-e2e-unindexed-301",
        )

    def test_e2e_04_ocr_service_outage_and_automatic_circuit_breaker_fallback(self) -> None:
        """E2E-04: Queda do microsserviço de OCR (503) com fallback automático para o Tesseract legado."""
        self.gateway.simulate_ocr_service_fault = True

        # Com ff_ocr_auto_fallback = True (padrão), o upload não falha e usa o parser legado
        fallback_res = self.gateway.process_ocr(
            document_id="doc-e2e-fallback-401",
            title="Documento Processado em Fallback Resiliente",
            filename="fallback_doc.pdf",
            mime_type="application/pdf",
            content_bytes=b"Processamento resiliente via fallback automatico para o monolito",
            tags=["resiliencia", "fallback"],
            phase="degraded_fault",
        )
        self.assertEqual(fallback_res["status_code"], 200)
        self.assertEqual(fallback_res["ocr_source"], "legacy-tesseract")
        self.assertIn("[LEGACY-TESSERACT-MONOLITH]", fallback_res["body"]["text"])

    def test_e2e_05_full_rollback_rehearsal_via_feature_toggles(self) -> None:
        """E2E-05: Ensaio completo de Rollback Operacional via Feature Toggles (Frontend + Backend)."""
        # Comuta todas as feature flags de fluxo moderno para False (Rollback para o Monólito)
        self.gateway.flags.set_override(
            "ff_ocr_microservice",
            False,
            reason="rollback_rehearsal_high_latency_alert",
        )
        self.gateway.flags.set_override(
            "ff_search_microservice",
            False,
            reason="rollback_rehearsal_index_lag_alert",
        )
        self.gateway.flags.set_override(
            "ff_view_microservice",
            False,
            reason="rollback_rehearsal_ui_consistency",
        )

        # Valida comutação imediata no Frontend
        ui_rollback = self.frontend_ui.get_ui_state(user_id="eugenio.santana")
        self.assertTrue(ui_rollback["banners"]["rollback_active"])
        self.assertEqual(
            ui_rollback["active_routes"]["ocr_upload_endpoint"],
            "/api/documents/post_document/",
        )
        self.assertEqual(
            ui_rollback["active_routes"]["search_query_endpoint"],
            "/api/documents/?query=",
        )

        # Executa os 3 fluxos críticos em modo Rollback (Legacy Flow)
        rollback_docs = [
            ("doc-rb-501", "Ordem deServico Manutencao Preventiva", b"Manutencao preventiva geradores data center"),
            ("doc-rb-502", "Politica de Seguranca da Informacao", b"Controle de acesso IAM rotacao de chaves JWT"),
            ("doc-rb-503", "Relatorio de Rollback Operacional", b"Validacao de reversao instantanea via feature flags"),
        ]
        for doc_id, title, body_bytes in rollback_docs:
            res_ocr = self.gateway.process_ocr(
                document_id=doc_id,
                title=title,
                filename=f"{doc_id}.pdf",
                mime_type="application/pdf",
                content_bytes=body_bytes,
                tags=["rollback", "legado"],
                phase="rollback_legacy",
            )
            self.assertEqual(res_ocr["status_code"], 200)
            self.assertEqual(res_ocr["flow"], "legacy")
            self.assertEqual(res_ocr["ocr_source"], "legacy-tesseract")

        # Busca em modo Rollback (consulta banco legado do monólito e encontra tanto docs antigos quanto novos!)
        res_search = self.gateway.search_documents(
            query="reversao",
            phase="rollback_legacy",
        )
        self.assertEqual(res_search["status_code"], 200)
        self.assertEqual(res_search["flow"], "legacy")
        self.assertEqual(res_search["body"]["total"], 1)
        self.assertEqual(
            res_search["body"]["results"][0]["search_backend"],
            "monolith-legacy-db",
        )

        # Visualização em modo Rollback
        res_view = self.gateway.view_document(
            document_id="doc-rb-503",
            phase="rollback_legacy",
        )
        self.assertEqual(res_view["status_code"], 200)
        self.assertEqual(res_view["flow"], "legacy")
        self.assertEqual(res_view["body"]["viewer_mode"], "legacy-monolith")

        # Re-habilita os microsserviços após estabilização e valida que o Dual-Write manteve o Search Service íntegro
        self.gateway.flags.set_override("ff_ocr_microservice", True, reason="post_rollback_recovery")
        self.gateway.flags.set_override("ff_search_microservice", True, reason="post_rollback_recovery")
        self.gateway.flags.set_override("ff_view_microservice", True, reason="post_rollback_recovery")

        res_search_modern_again = self.gateway.search_documents(
            query="reversao",
            phase="recovery",
        )
        self.assertEqual(res_search_modern_again["status_code"], 200)
        self.assertEqual(res_search_modern_again["flow"], "modern")
        self.assertEqual(res_search_modern_again["body"]["total"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
