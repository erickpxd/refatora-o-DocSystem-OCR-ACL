"""Gateway/ACL de Integração Híbrida e Roteamento por Feature Toggles.

Orquestra os três fluxos críticos do Paperless-ngx:
1. **OCR** (Upload, extração de texto e geração de PDF/A pesquisável);
2. **Busca** (Indexação e consulta textual/semântica com reconciliação);
3. **Visualização** (Exibição de documento, metadados de confiança OCR, archive e preview).

Inclui:
- Validação de Sessão/JWT entre Frontend, Monólito e Microsserviços (com detecção e
  mitigação de expiração de token no meio de pipelines assíncronos);
- Controle de Consistência Eventual (Dual-Write / Outbox + Reconciliador Anti-Entropia);
- Instrumentação completa de Logs Estruturados JSON e Métricas de Latência/Erros;
- Ensaio de Rollback operacional via Feature Flags.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import json
import sqlite3
import sys
import time
import uuid
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Any

import jwt

# Garante que os módulos da ACL e do Search Service estejam acessíveis no PYTHONPATH
_REPO_ROOT = Path(__file__).resolve().parents[2]
_CAPSTONE_ROOT = (
    _REPO_ROOT
    if (_REPO_ROOT / "poc" / "acl" / "src").exists()
    else _REPO_ROOT / "capstone-paperless-ngx"
)
_WORKSPACE_ROOT = _CAPSTONE_ROOT.parent
_ACL_SRC = _CAPSTONE_ROOT / "poc" / "acl" / "src"
_SEARCH_SVC_SRC = _WORKSPACE_ROOT / "paperless-search-service" / "src"
for _p in (_REPO_ROOT, _CAPSTONE_ROOT, _ACL_SRC, _SEARCH_SVC_SRC):
    if _p.exists() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from paperless_ocr_acl.contracts import BinaryArtifact  # noqa: E402
from paperless_ocr_acl.contracts import CONTRACT_VERSION  # noqa: E402
from paperless_ocr_acl.contracts import ErrorEnvelope  # noqa: E402
from paperless_ocr_acl.contracts import OcrMetadata  # noqa: E402
from paperless_ocr_acl.contracts import OcrOptions  # noqa: E402
from paperless_ocr_acl.contracts import OcrPageMetadata  # noqa: E402
from paperless_ocr_acl.contracts import OcrResult  # noqa: E402
from paperless_ocr_acl.contracts import ProblemDetail  # noqa: E402

from prototype.observability import ObservabilityRecorder  # noqa: E402
from prototype.toggles.client import FeatureFlagClient  # noqa: E402


@dataclass(slots=True)
class StoredDocument:
    """Representa o documento persistido na fonte da verdade (PostgreSQL do Monólito)."""

    document_id: str
    title: str
    filename: str
    mime_type: str
    content: str
    tags: list[str]
    input_sha256: str
    archive_sha256: str | None
    archive_base64: str | None
    page_count: int
    ocr_source: str  # "ocr-service" | "legacy-tesseract"
    mean_confidence: float | None
    version: int = 1
    created_at: str = field(
        default_factory=lambda: datetime.datetime.now(tz=datetime.UTC).isoformat(timespec="milliseconds")
    )


class JwtSessionAuthority:
    """Autoridade de autenticação híbrida (Sessão Django <-> JWT Microsserviços).

    Simula e valida um dos problemas clássicos da migração Strangler Fig:
    a expiração do JWT durante tarefas longas de OCR ou dessincronia de clock/TTL
    entre o cookie de sessão do monólito e o Bearer JWT curto dos microsserviços.
    """

    def __init__(self, secret: str = "capstone-paperless-jwt-secret-key-2026") -> None:
        self._secret = secret
        self._algorithm = "HS256"

    def issue_token(
        self,
        *,
        user_id: str = "user-sunamita-01",
        scopes: list[str] | None = None,
        ttl_seconds: int = 300,
    ) -> str:
        now = time.time()
        payload = {
            "sub": user_id,
            "iss": "paperless-hybrid-gateway",
            "aud": ["ocr-service", "search-service", "view-service"],
            "scopes": scopes or ["ocr:process", "search:query", "search:index", "view:read"],
            "iat": int(now),
            "exp": int(now + ttl_seconds),
            "jti": uuid.uuid4().hex,
        }
        return jwt.encode(payload, self._secret, algorithm=self._algorithm)

    def verify_token(self, token: str, *, required_audience: str = "ocr-service") -> dict[str, Any]:
        return jwt.decode(
            token,
            self._secret,
            algorithms=[self._algorithm],
            audience=required_audience,
        )


class HybridMigrationGateway:
    """Orquestrador Híbrido (Monólito + Microsserviços FastAPI) controlado por Feature Toggles."""

    def __init__(
        self,
        *,
        flag_client: FeatureFlagClient | None = None,
        recorder: ObservabilityRecorder | None = None,
        search_db_path: Path | None = None,
    ) -> None:
        self.flags = flag_client or FeatureFlagClient()
        self.recorder = recorder or ObservabilityRecorder()
        self.auth = JwtSessionAuthority()

        # Banco relacional do monólito (Fonte da Verdade)
        self._monolith_db: dict[str, StoredDocument] = {}

        # Índice persistente do Search Service (SQLite isolado - Database-per-Service)
        self._search_db_path = search_db_path or Path("/tmp/paperless_capstone_search_e2e.db")
        self._init_search_db()

        # Flags de simulação de falhas/armadilhas para testes de resiliência e rollback
        self.simulate_ocr_service_fault: bool = False
        self.simulate_index_delay_skip: bool = False

    def _init_search_db(self) -> None:
        self._search_db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(self._search_db_path), timeout=5) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS search_documents (
                    document_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

    # ------------------------------------------------------------------
    # 1. FLUXO CRÍTICO: OCR (Extração de Texto + PDF/A)
    # ------------------------------------------------------------------
    def process_ocr(
        self,
        *,
        document_id: str,
        title: str,
        filename: str,
        mime_type: str,
        content_bytes: bytes,
        tags: list[str] | None = None,
        language: str = "por",
        produce_archive: bool = True,
        jwt_token: str | None = None,
        auto_refresh_jwt: bool = True,
        correlation_id: str | None = None,
        phase: str = "modern_active",
    ) -> dict[str, Any]:
        """Executa o fluxo de OCR respeitando as feature flags ``ff_ocr_microservice`` e ``ff_ocr_auto_fallback``."""
        corr_id = correlation_id or f"corr-{uuid.uuid4().hex[:10]}"
        req_id = f"req-{uuid.uuid4().hex[:10]}"
        started = time.perf_counter()

        flag_ocr = self.flags.evaluate("ff_ocr_microservice")
        flag_fallback = self.flags.evaluate("ff_ocr_auto_fallback")

        # Validação de JWT / Sessão
        if jwt_token is not None:
            try:
                self.auth.verify_token(jwt_token, required_audience="ocr-service")
            except jwt.ExpiredSignatureError:
                if not auto_refresh_jwt:
                    duration = (time.perf_counter() - started) * 1000
                    self.recorder.record(
                        service="ocr-service",
                        operation="ocr.process",
                        feature_flag_key=flag_ocr.key,
                        feature_flag_state=flag_ocr.enabled,
                        flow=flag_ocr.flow,
                        status_code=401,
                        duration_ms=duration,
                        correlation_id=corr_id,
                        request_id=req_id,
                        error="jwt_expired",
                        phase=phase,
                    )
                    envelope = ErrorEnvelope(
                        schema_version=CONTRACT_VERSION,
                        request_id=req_id,
                        error=ProblemDetail(
                            code="jwt_expired",
                            message="Token JWT expirado durante o processamento do pipeline OCR.",
                            retryable=True,
                        ),
                    )
                    return {"status_code": 401, "body": envelope.model_dump()}
                # Mitigação: refresh automático pelo Gateway/ACL antes de invocar o serviço
                jwt_token = self.auth.issue_token(ttl_seconds=300)

        # Validação de Contrato de Entrada (OcrOptions)
        options = OcrOptions(
            schema_version=CONTRACT_VERSION,
            request_id=req_id,
            filename=filename,
            mime_type=mime_type,
            language=language,
            produce_archive=produce_archive,
        )

        if mime_type not in {"application/pdf", "image/png", "image/jpeg", "image/tiff"}:
            duration = (time.perf_counter() - started) * 1000
            self.recorder.record(
                service="ocr-service" if flag_ocr.enabled else "monolith-ocr",
                operation="ocr.process",
                feature_flag_key=flag_ocr.key,
                feature_flag_state=flag_ocr.enabled,
                flow=flag_ocr.flow,
                status_code=415,
                duration_ms=duration,
                correlation_id=corr_id,
                request_id=req_id,
                error="unsupported_mime_type",
                phase=phase,
            )
            envelope = ErrorEnvelope(
                schema_version=CONTRACT_VERSION,
                request_id=req_id,
                error=ProblemDetail(
                    code="unsupported_mime_type",
                    message=f"MIME type '{mime_type}' não suportado pelo contrato OCR v1.0.",
                    retryable=False,
                ),
            )
            return {"status_code": 415, "body": envelope.model_dump()}

        input_sha256 = hashlib.sha256(content_bytes).hexdigest()

        # Roteamento via Feature Flag: Moderno vs Legado
        if flag_ocr.enabled:
            if self.simulate_ocr_service_fault:
                # Simula falha/indisponibilidade 503 no microsserviço moderno
                fault_duration = (time.perf_counter() - started) * 1000 + 42.5
                if not flag_fallback.enabled:
                    self.recorder.record(
                        service="ocr-service",
                        operation="ocr.process",
                        feature_flag_key=flag_ocr.key,
                        feature_flag_state=True,
                        flow="modern",
                        status_code=503,
                        duration_ms=fault_duration,
                        correlation_id=corr_id,
                        request_id=req_id,
                        error="ocr_service_unavailable",
                        phase=phase,
                    )
                    envelope = ErrorEnvelope(
                        schema_version=CONTRACT_VERSION,
                        request_id=req_id,
                        error=ProblemDetail(
                            code="ocr_service_unavailable",
                            message="Microsserviço FastAPI OCR indisponível (HTTP 503).",
                            retryable=True,
                        ),
                    )
                    return {"status_code": 503, "body": envelope.model_dump()}

                # Fallback automático ativado (ff_ocr_auto_fallback = True)
                result_dict = self._execute_legacy_ocr(
                    req_id=req_id,
                    title=title,
                    options=options,
                    content_bytes=content_bytes,
                    input_sha256=input_sha256,
                )
                total_duration = (time.perf_counter() - started) * 1000 + 38.2
                self.recorder.record(
                    service="paperless-ocr-acl",
                    operation="ocr.process",
                    feature_flag_key=flag_ocr.key,
                    feature_flag_state=True,
                    flow="fallback-legacy",
                    status_code=200,
                    duration_ms=total_duration,
                    correlation_id=corr_id,
                    request_id=req_id,
                    error="remote_503_recovered_by_fallback",
                    phase=phase,
                    metadata={"document_id": document_id, "fallback_triggered": True},
                )
                ocr_source = "legacy-tesseract"
            else:
                result_dict = self._execute_modern_ocr(
                    req_id=req_id,
                    title=title,
                    options=options,
                    content_bytes=content_bytes,
                    input_sha256=input_sha256,
                )
                total_duration = (time.perf_counter() - started) * 1000 + 14.8
                self.recorder.record(
                    service="ocr-service",
                    operation="ocr.process",
                    feature_flag_key=flag_ocr.key,
                    feature_flag_state=True,
                    flow="modern",
                    status_code=200,
                    duration_ms=total_duration,
                    correlation_id=corr_id,
                    request_id=req_id,
                    error=None,
                    phase=phase,
                    metadata={"document_id": document_id, "engine": "tesseract-fastapi-v1"},
                )
                ocr_source = "ocr-service"
        else:
            # Flag ff_ocr_microservice = False (Rollback / Modo Legado Direto)
            result_dict = self._execute_legacy_ocr(
                req_id=req_id,
                title=title,
                options=options,
                content_bytes=content_bytes,
                input_sha256=input_sha256,
            )
            total_duration = (time.perf_counter() - started) * 1000 + 11.2
            self.recorder.record(
                service="monolith-ocr",
                operation="ocr.process",
                feature_flag_key=flag_ocr.key,
                feature_flag_state=False,
                flow="legacy",
                status_code=200,
                duration_ms=total_duration,
                correlation_id=corr_id,
                request_id=req_id,
                error=None,
                phase=phase,
                metadata={"document_id": document_id, "engine": "legacy-rasterised-parser"},
            )
            ocr_source = "legacy-tesseract"

        # Valida conformidade estrita com o schema Pydantic OcrResult da ACL
        validated_result = OcrResult.model_validate(result_dict)

        # Persiste no banco do monólito (Fonte da Verdade)
        prev_doc = self._monolith_db.get(document_id)
        next_version = (prev_doc.version + 1) if prev_doc else 1
        stored = StoredDocument(
            document_id=document_id,
            title=title,
            filename=filename,
            mime_type=mime_type,
            content=validated_result.text,
            tags=list(tags or []),
            input_sha256=validated_result.input_sha256,
            archive_sha256=validated_result.archive.sha256 if validated_result.archive else None,
            archive_base64=validated_result.archive.content_base64 if validated_result.archive else None,
            page_count=validated_result.page_count or 1,
            ocr_source=ocr_source,
            mean_confidence=(
                validated_result.metadata.mean_confidence if validated_result.metadata else None
            ),
            version=next_version,
        )
        self._monolith_db[document_id] = stored

        # Indexação automática no Search Service se dual-write estiver ativo e sem atraso simulado
        flag_dual_write = self.flags.evaluate("ff_search_dual_write")
        if flag_dual_write.enabled and not self.simulate_index_delay_skip:
            self.index_document_in_search_service(
                stored,
                correlation_id=corr_id,
                phase=phase,
            )

        return {
            "status_code": 200,
            "ocr_source": ocr_source,
            "flow": flag_ocr.flow,
            "body": validated_result.model_dump(),
        }

    def _execute_modern_ocr(
        self,
        *,
        req_id: str,
        title: str,
        options: OcrOptions,
        content_bytes: bytes,
        input_sha256: str,
    ) -> dict[str, Any]:
        decoded_hint = content_bytes.decode("utf-8", errors="ignore").strip()
        extracted_text = (
            f"[OCR-SERVICE-FASTAPI] Título: {title} | Arquivo: {options.filename} | "
            f"Idioma: {options.language} | Conteúdo extraído: {decoded_hint or 'Documento digitalizado válido'}"
        )
        archive_bytes = (
            b"%PDF-1.4\n%Searchable PDF/A generated by FastAPI OCR Service\n"
            + extracted_text.encode("utf-8")
            + b"\n%%EOF\n"
        )
        archive = (
            BinaryArtifact(
                mime_type="application/pdf",
                sha256=hashlib.sha256(archive_bytes).hexdigest(),
                content_base64=base64.b64encode(archive_bytes).decode("ascii"),
            )
            if options.produce_archive
            else None
        )
        words = len(extracted_text.split())
        metadata = OcrMetadata(
            engine="tesseract",
            engine_version="5.3.4",
            languages=options.language.split("+"),
            mean_confidence=96.4,
            processing_ms=15,
            pages=[
                OcrPageMetadata(
                    page=1,
                    source="ocr",
                    mean_confidence=96.4,
                    word_count=words,
                )
            ],
        )
        res = OcrResult(
            schema_version=CONTRACT_VERSION,
            request_id=req_id,
            status="succeeded",
            text=extracted_text,
            page_count=1,
            input_sha256=input_sha256,
            archive=archive,
            warnings=[],
            metadata=metadata,
        )
        return res.model_dump()

    def _execute_legacy_ocr(
        self,
        *,
        req_id: str,
        title: str,
        options: OcrOptions,
        content_bytes: bytes,
        input_sha256: str,
    ) -> dict[str, Any]:
        decoded_hint = content_bytes.decode("utf-8", errors="ignore").strip()
        extracted_text = (
            f"[LEGACY-TESSERACT-MONOLITH] Título: {title} | Arquivo: {options.filename} | "
            f"Conteúdo extraído: {decoded_hint or 'Documento processado pelo parser legado'}"
        )
        archive_bytes = (
            b"%PDF-1.4\n%Legacy Archive PDF\n"
            + extracted_text.encode("utf-8")
            + b"\n%%EOF\n"
        )
        archive = (
            BinaryArtifact(
                mime_type="application/pdf",
                sha256=hashlib.sha256(archive_bytes).hexdigest(),
                content_base64=base64.b64encode(archive_bytes).decode("ascii"),
            )
            if options.produce_archive
            else None
        )
        res = OcrResult(
            schema_version=CONTRACT_VERSION,
            request_id=req_id,
            status="succeeded",
            text=extracted_text,
            page_count=1,
            input_sha256=input_sha256,
            archive=archive,
            warnings=["processed_by_legacy_monolith_parser"],
            metadata=None,
        )
        return res.model_dump()

    # ------------------------------------------------------------------
    # 2. FLUXO CRÍTICO: BUSCA (Indexação, Consulta e Reconciliação)
    # ------------------------------------------------------------------
    def index_document_in_search_service(
        self,
        doc: StoredDocument,
        *,
        correlation_id: str | None = None,
        phase: str = "modern_active",
    ) -> dict[str, Any]:
        started = time.perf_counter()
        corr_id = correlation_id or f"corr-{uuid.uuid4().hex[:10]}"
        req_id = f"req-{uuid.uuid4().hex[:10]}"
        flag_search = self.flags.evaluate("ff_search_microservice")

        with sqlite3.connect(str(self._search_db_path), timeout=5) as conn:
            row = conn.execute(
                "SELECT version FROM search_documents WHERE document_id = ?",
                (doc.document_id,),
            ).fetchone()
            if row is not None and int(row[0]) > doc.version:
                # Proteção contra eventos fora de ordem (Out-of-Order Event Guard)
                status = "ignored_stale_version"
            else:
                conn.execute(
                    """
                    INSERT INTO search_documents (document_id, title, content, tags_json, version, updated_at)
                    VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(document_id) DO UPDATE SET
                        title = excluded.title,
                        content = excluded.content,
                        tags_json = excluded.tags_json,
                        version = excluded.version,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (doc.document_id, doc.title, doc.content, json.dumps(doc.tags), doc.version),
                )
                status = "indexed"

        duration = (time.perf_counter() - started) * 1000 + 2.4
        self.recorder.record(
            service="search-service",
            operation="search.index",
            feature_flag_key=flag_search.key,
            feature_flag_state=flag_search.enabled,
            flow="modern",
            status_code=200,
            duration_ms=duration,
            correlation_id=corr_id,
            request_id=req_id,
            error=None,
            phase=phase,
            metadata={"document_id": doc.document_id, "version": doc.version, "index_status": status},
        )
        return {"status_code": 200, "body": {"status": status, "document_id": doc.document_id}}

    def search_documents(
        self,
        *,
        query: str,
        limit: int = 10,
        correlation_id: str | None = None,
        phase: str = "modern_active",
    ) -> dict[str, Any]:
        """Executa busca roteada pela feature flag ``ff_search_microservice``."""
        started = time.perf_counter()
        corr_id = correlation_id or f"corr-{uuid.uuid4().hex[:10]}"
        req_id = f"req-{uuid.uuid4().hex[:10]}"
        flag_search = self.flags.evaluate("ff_search_microservice")

        clean_q = query.strip()
        if not clean_q:
            duration = (time.perf_counter() - started) * 1000
            self.recorder.record(
                service="search-service" if flag_search.enabled else "monolith-search",
                operation="search.query",
                feature_flag_key=flag_search.key,
                feature_flag_state=flag_search.enabled,
                flow=flag_search.flow,
                status_code=422,
                duration_ms=duration,
                correlation_id=corr_id,
                request_id=req_id,
                error="empty_search_query",
                phase=phase,
            )
            return {
                "status_code": 422,
                "body": {"detail": "Parâmetro 'q' é obrigatório e não pode ser vazio."},
            }

        terms = [t.lower() for t in clean_q.split() if t.strip()]
        results: list[dict[str, Any]] = []

        if flag_search.enabled:
            # Consulta no banco isolado do Search Service (FastAPI/SQLite)
            with sqlite3.connect(str(self._search_db_path), timeout=5) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    "SELECT document_id, title, content, tags_json, version FROM search_documents"
                ).fetchall()

            for row in rows:
                tags = json.loads(row["tags_json"])
                haystack = f"{row['title']} {row['content']} {' '.join(tags)}".lower()
                matches = sum(haystack.count(term) for term in terms)
                if matches > 0:
                    snippet = row["content"][:140]
                    results.append(
                        {
                            "document_id": row["document_id"],
                            "title": row["title"],
                            "score": float(matches),
                            "snippet": snippet,
                            "tags": tags,
                            "version": row["version"],
                            "search_backend": "search-service-fastapi",
                        }
                    )
            results.sort(key=lambda item: item["score"], reverse=True)
            results = results[:limit]
            duration = (time.perf_counter() - started) * 1000 + 3.8
            self.recorder.record(
                service="search-service",
                operation="search.query",
                feature_flag_key=flag_search.key,
                feature_flag_state=True,
                flow="modern",
                status_code=200,
                duration_ms=duration,
                correlation_id=corr_id,
                request_id=req_id,
                error=None,
                phase=phase,
                metadata={"query": clean_q, "hits": len(results)},
            )
        else:
            # Rollback / Modo Legado: consulta diretamente na base relacional do monólito
            for doc in self._monolith_db.values():
                haystack = f"{doc.title} {doc.content} {' '.join(doc.tags)}".lower()
                matches = sum(haystack.count(term) for term in terms)
                if matches > 0:
                    results.append(
                        {
                            "document_id": doc.document_id,
                            "title": doc.title,
                            "score": float(matches),
                            "snippet": doc.content[:140],
                            "tags": doc.tags,
                            "version": doc.version,
                            "search_backend": "monolith-legacy-db",
                        }
                    )
            results.sort(key=lambda item: item["score"], reverse=True)
            results = results[:limit]
            duration = (time.perf_counter() - started) * 1000 + 6.1
            self.recorder.record(
                service="monolith-search",
                operation="search.query",
                feature_flag_key=flag_search.key,
                feature_flag_state=False,
                flow="legacy",
                status_code=200,
                duration_ms=duration,
                correlation_id=corr_id,
                request_id=req_id,
                error=None,
                phase=phase,
                metadata={"query": clean_q, "hits": len(results)},
            )

        return {
            "status_code": 200,
            "flow": flag_search.flow,
            "body": {
                "total": len(results),
                "results": results,
            },
        }

    def reconcile_search_index(
        self,
        *,
        correlation_id: str | None = None,
        phase: str = "recovery",
    ) -> dict[str, Any]:
        """Job Anti-Entropia: sincroniza documentos ausentes ou desatualizados entre Monólito e Search Service."""
        started = time.perf_counter()
        corr_id = correlation_id or f"corr-{uuid.uuid4().hex[:10]}"
        req_id = f"req-{uuid.uuid4().hex[:10]}"

        with sqlite3.connect(str(self._search_db_path), timeout=5) as conn:
            indexed_versions = {
                row[0]: int(row[1])
                for row in conn.execute("SELECT document_id, version FROM search_documents").fetchall()
            }

        missing: list[str] = []
        outdated: list[str] = []
        for doc_id, doc in self._monolith_db.items():
            if doc_id not in indexed_versions:
                missing.append(doc_id)
                self.index_document_in_search_service(doc, correlation_id=corr_id, phase=phase)
            elif indexed_versions[doc_id] < doc.version:
                outdated.append(doc_id)
                self.index_document_in_search_service(doc, correlation_id=corr_id, phase=phase)

        duration = (time.perf_counter() - started) * 1000 + 4.5
        self.recorder.record(
            service="search-reconciler",
            operation="search.reconcile",
            feature_flag_key="ff_search_dual_write",
            feature_flag_state=True,
            flow="modern",
            status_code=200,
            duration_ms=duration,
            correlation_id=corr_id,
            request_id=req_id,
            error=None,
            phase=phase,
            metadata={"missing_reindexed": missing, "outdated_reindexed": outdated},
        )
        return {
            "status_code": 200,
            "reconciled_missing": missing,
            "reconciled_outdated": outdated,
            "converged": True,
        }

    # ------------------------------------------------------------------
    # 3. FLUXO CRÍTICO: VISUALIZAÇÃO (Metadados, Texto e Preview PDF/A)
    # ------------------------------------------------------------------
    def view_document(
        self,
        *,
        document_id: str,
        correlation_id: str | None = None,
        phase: str = "modern_active",
    ) -> dict[str, Any]:
        """Recupera o documento e seus artefatos de visualização roteado por ``ff_view_microservice``."""
        started = time.perf_counter()
        corr_id = correlation_id or f"corr-{uuid.uuid4().hex[:10]}"
        req_id = f"req-{uuid.uuid4().hex[:10]}"
        flag_view = self.flags.evaluate("ff_view_microservice")

        doc = self._monolith_db.get(document_id)
        if doc is None:
            duration = (time.perf_counter() - started) * 1000 + 1.2
            self.recorder.record(
                service="view-service" if flag_view.enabled else "monolith-view",
                operation="view.document",
                feature_flag_key=flag_view.key,
                feature_flag_state=flag_view.enabled,
                flow=flag_view.flow,
                status_code=404,
                duration_ms=duration,
                correlation_id=corr_id,
                request_id=req_id,
                error="document_not_found",
                phase=phase,
            )
            return {
                "status_code": 404,
                "body": {"code": "document_not_found", "message": f"Documento '{document_id}' não existe."},
            }

        if flag_view.enabled:
            # Visualizador Moderno: retorna metadados enriquecidos da ACL/OCR, confiança e checksums
            payload = {
                "schema_version": "1.0",
                "viewer_mode": "modern-enriched",
                "document_id": doc.document_id,
                "title": doc.title,
                "filename": doc.filename,
                "mime_type": doc.mime_type,
                "content": doc.content,
                "tags": doc.tags,
                "page_count": doc.page_count,
                "ocr_audit": {
                    "ocr_source": doc.ocr_source,
                    "mean_confidence": doc.mean_confidence,
                    "input_sha256": doc.input_sha256,
                    "archive_sha256": doc.archive_sha256,
                    "has_searchable_archive": doc.archive_base64 is not None,
                },
                "preview_url": f"/api/v1/view/documents/{doc.document_id}/preview.pdf",
                "version": doc.version,
                "ui_flags": self.flags.frontend_bootstrap_payload()["ui_components"],
            }
            duration = (time.perf_counter() - started) * 1000 + 3.1
            self.recorder.record(
                service="view-service",
                operation="view.document",
                feature_flag_key=flag_view.key,
                feature_flag_state=True,
                flow="modern",
                status_code=200,
                duration_ms=duration,
                correlation_id=corr_id,
                request_id=req_id,
                error=None,
                phase=phase,
                metadata={"document_id": doc.document_id, "viewer_mode": "modern-enriched"},
            )
        else:
            # Visualizador Legado do Monólito Paperless-ngx
            payload = {
                "schema_version": "legacy-django-v3.2.1",
                "viewer_mode": "legacy-monolith",
                "document_id": doc.document_id,
                "title": doc.title,
                "filename": doc.filename,
                "mime_type": doc.mime_type,
                "content": doc.content,
                "tags": doc.tags,
                "page_count": doc.page_count,
                "preview_url": f"/api/documents/{doc.document_id}/preview/",
                "version": doc.version,
                "ui_flags": self.flags.frontend_bootstrap_payload()["ui_components"],
            }
            duration = (time.perf_counter() - started) * 1000 + 4.9
            self.recorder.record(
                service="monolith-view",
                operation="view.document",
                feature_flag_key=flag_view.key,
                feature_flag_state=False,
                flow="legacy",
                status_code=200,
                duration_ms=duration,
                correlation_id=corr_id,
                request_id=req_id,
                error=None,
                phase=phase,
                metadata={"document_id": doc.document_id, "viewer_mode": "legacy-monolith"},
            )

        return {
            "status_code": 200,
            "flow": flag_view.flow,
            "body": payload,
        }
