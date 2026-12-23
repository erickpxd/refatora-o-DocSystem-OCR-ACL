"""Definições canônicas dos Feature Toggles da migração do Paperless-ngx.

Cada flag mapeia:
- Nome no FlagSmith (ex.: ``ff_ocr_microservice``);
- Variável de ambiente correspondente no ``docker-compose.yml``;
- Escopo (``backend``, ``frontend`` ou ``fullstack``);
- Fluxo afetado (``ocr``, ``search``, ``view``, ``resilience``);
- Valor padrão seguro (legado/estável).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

FlagScope = Literal["backend", "frontend", "fullstack"]
FlowDomain = Literal["ocr", "search", "view", "resilience"]


@dataclass(frozen=True, slots=True)
class FeatureFlagDefinition:
    """Metadados e política de um sinalizador de recurso."""

    key: str
    env_var: str
    scope: FlagScope
    domain: FlowDomain
    default_enabled: bool
    description: str
    rollback_action: str
    legacy_target: str
    modern_target: str


DEFAULT_FLAGS: dict[str, FeatureFlagDefinition] = {
    "ff_ocr_microservice": FeatureFlagDefinition(
        key="ff_ocr_microservice",
        env_var="OCR_ACL_ENABLED",
        scope="fullstack",
        domain="ocr",
        default_enabled=True,
        description=(
            "Ativa a Anti-Corruption Layer (ACL) no worker Celery para delegar "
            "a extração de texto (OCR) ao microsserviço FastAPI (ocr-service:8001)."
        ),
        rollback_action=(
            "Definir ff_ocr_microservice=false (ou OCR_ACL_ENABLED=false); "
            "ParserRegistry retorna imediatamente ao RasterisedDocumentParser (Tesseract local)."
        ),
        legacy_target="monolith://paperless.parsers.tesseract.RasterisedDocumentParser",
        modern_target="http://ocr-service:8001/api/v1/ocr/process",
    ),
    "ff_ocr_auto_fallback": FeatureFlagDefinition(
        key="ff_ocr_auto_fallback",
        env_var="OCR_ACL_FALLBACK_ENABLED",
        scope="backend",
        domain="resilience",
        default_enabled=True,
        description=(
            "Habilita circuit-breaking/fallback automático para o parser Tesseract "
            "do monólito caso o microsserviço de OCR apresente timeout, erro 5xx ou falha de contrato."
        ),
        rollback_action=(
            "Manter true em produção para zero-downtime no upload; false apenas em testes estritos de falha."
        ),
        legacy_target="monolith://fallback-tesseract",
        modern_target="acl://circuit-breaker-fallback",
    ),
    "ff_search_microservice": FeatureFlagDefinition(
        key="ff_search_microservice",
        env_var="FF_SEARCH_MICROSERVICE_ENABLED",
        scope="fullstack",
        domain="search",
        default_enabled=True,
        description=(
            "Roteia consultas de busca textual/semântica e indexação para o "
            "microsserviço FastAPI (search-service:8002) em vez da busca acoplada ao banco do monólito."
        ),
        rollback_action=(
            "Definir ff_search_microservice=false (ou FF_SEARCH_MICROSERVICE_ENABLED=false); "
            "buscas voltam instantaneamente para o índice nativo do Paperless-ngx (/api/documents/?query=)."
        ),
        legacy_target="monolith://paperless.documents.search.legacy_index",
        modern_target="http://search-service:8002/api/v1/search/query",
    ),
    "ff_view_microservice": FeatureFlagDefinition(
        key="ff_view_microservice",
        env_var="FF_VIEW_MICROSERVICE_ENABLED",
        scope="fullstack",
        domain="view",
        default_enabled=True,
        description=(
            "Habilita o endpoint moderno de visualização enriquecida (metadados de confiança OCR, "
            "checksums SHA-256, preview PDF/A pesquisável e highlights do serviço moderno)."
        ),
        rollback_action=(
            "Definir ff_view_microservice=false (ou FF_VIEW_MICROSERVICE_ENABLED=false); "
            "a UI consome o visualizador padrão do monólito (/api/documents/{id}/preview/)."
        ),
        legacy_target="monolith://paperless.documents.views.DocumentPreviewView",
        modern_target="http://gateway:8000/api/v1/view/documents",
    ),
    "ff_search_dual_write": FeatureFlagDefinition(
        key="ff_search_dual_write",
        env_var="FF_SEARCH_DUAL_WRITE_ENABLED",
        scope="backend",
        domain="search",
        default_enabled=True,
        description=(
            "Mantém indexação simultânea (Dual-Write / Outbox) no banco do monólito e no "
            "Search Service durante a migração gradual para garantir rollback sem perda de busca."
        ),
        rollback_action=(
            "Mesmo após rollback de leitura (ff_search_microservice=false), manter dual-write "
            "ou acionar reconciliação anti-entropia antes de reativar o Search Service."
        ),
        legacy_target="monolith://postgresql-only",
        modern_target="hybrid://postgresql+search-service-outbox",
    ),
}
