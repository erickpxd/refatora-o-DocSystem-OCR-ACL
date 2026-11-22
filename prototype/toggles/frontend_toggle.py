"""Wrapper de Feature Flags para o Frontend (SPA / Paperless-ngx UI Bridge).

Consome o endpoint ``/api/v1/toggles/bootstrap`` (ou FlagSmith JS SDK com fallback
determinístico) para comutar dinamicamente os elementos da interface web:
- Indicador do motor de OCR (FastAPI Microservice vs. Legacy Tesseract);
- Barra de Busca (Busca Híbrida/Semântica FastAPI vs. Busca SQL/Tantivy Legada);
- Visualizador de Documentos (Visualizador Enriquecido com SHA-256 e Confiança OCR vs. Clássico).
"""

from __future__ import annotations

from typing import Any

from prototype.toggles.client import FeatureFlagClient


class FrontendFeatureToggleController:
    """Controlador de estado de Feature Toggles na camada de apresentação (Frontend)."""

    def __init__(self, client: FeatureFlagClient) -> None:
        self._client = client

    def get_ui_state(self, *, user_id: str = "sunamita.santana", session_valid: bool = True) -> dict[str, Any]:
        bootstrap = self._client.frontend_bootstrap_payload(
            user_id=user_id,
            session_valid=session_valid,
        )
        flags = bootstrap["flags"]
        return {
            "user_id": user_id,
            "session_valid": session_valid,
            "active_routes": {
                "ocr_upload_endpoint": (
                    "/api/v1/ocr/process"
                    if flags["ff_ocr_microservice"]["enabled"]
                    else "/api/documents/post_document/"
                ),
                "search_query_endpoint": (
                    "/api/v1/search/query"
                    if flags["ff_search_microservice"]["enabled"]
                    else "/api/documents/?query="
                ),
                "document_view_endpoint": (
                    "/api/v1/view/documents/{id}"
                    if flags["ff_view_microservice"]["enabled"]
                    else "/api/documents/{id}/preview/"
                ),
            },
            "banners": {
                "rollback_active": not (
                    flags["ff_ocr_microservice"]["enabled"]
                    and flags["ff_search_microservice"]["enabled"]
                    and flags["ff_view_microservice"]["enabled"]
                ),
                "components": bootstrap["ui_components"],
            },
            "raw_flags": flags,
        }
