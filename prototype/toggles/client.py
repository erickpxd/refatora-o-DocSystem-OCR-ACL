"""Cliente de Feature Flags com integração FlagSmith e fallback 12-Factor (env vars).

Ordem de precedência de avaliação:
1. Override em tempo de execução (``set_override``) — usado para ensaios de rollback
   dinâmicos e comutação instantânea via API/Admin sem reiniciar containers.
2. FlagSmith Remote API (``FLAGSMITH_API_URL`` + ``FLAGSMITH_ENVIRONMENT_KEY``) —
   quando habilitado e acessível dentro do timeout estrito (ex.: 1.5s).
3. Variáveis de ambiente do ``docker-compose.yml`` (ex.: ``OCR_ACL_ENABLED``,
   ``FF_SEARCH_MICROSERVICE_ENABLED``, ``FF_VIEW_MICROSERVICE_ENABLED``).
4. Valor padrão seguro definido em ``DEFAULT_FLAGS``.
"""

from __future__ import annotations

import datetime
import json
import os
import time
from dataclasses import dataclass
from typing import Any

import httpx

from prototype.toggles.definitions import DEFAULT_FLAGS
from prototype.toggles.definitions import FeatureFlagDefinition


def _parse_bool(raw: str | bool | None, *, default: bool) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on", "enabled"}


@dataclass(frozen=True, slots=True)
class FlagEvaluation:
    """Resultado auditável da avaliação de uma Feature Flag."""

    key: str
    enabled: bool
    source: str  # "runtime_override" | "flagsmith" | "environment" | "default"
    flow: str    # "modern" | "legacy"
    target: str
    evaluated_at: str
    evaluation_ms: float
    env_var: str
    scope: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "enabled": self.enabled,
            "source": self.source,
            "flow": self.flow,
            "target": self.target,
            "evaluated_at": self.evaluated_at,
            "evaluation_ms": self.evaluation_ms,
            "env_var": self.env_var,
            "scope": self.scope,
        }


class FeatureFlagClient:
    """Provedor unificado de Feature Toggles (FlagSmith + Env Fallback + Runtime Override)."""

    def __init__(
        self,
        *,
        flagsmith_api_url: str | None = None,
        flagsmith_env_key: str | None = None,
        timeout_seconds: float = 1.5,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._api_url = (
            flagsmith_api_url
            or os.getenv("FLAGSMITH_API_URL", "http://flagsmith:8000/api/v1")
        ).rstrip("/")
        self._env_key = (
            flagsmith_env_key
            if flagsmith_env_key is not None
            else os.getenv("FLAGSMITH_ENVIRONMENT_KEY", "").strip()
        )
        self._timeout = timeout_seconds
        self._transport = transport
        self._overrides: dict[str, bool] = {}
        self._remote_cache: dict[str, bool] = {}
        self._audit_history: list[dict[str, Any]] = []

    def set_override(self, key: str, enabled: bool, *, reason: str = "manual_toggle") -> FlagEvaluation:
        """Altera o estado de uma flag em tempo de execução (ex.: ensaio de rollback)."""
        if key not in DEFAULT_FLAGS:
            raise KeyError(f"Feature flag desconhecida: {key}")
        previous = self.evaluate(key)
        self._overrides[key] = bool(enabled)
        current = self.evaluate(key)
        self._audit_history.append(
            {
                "timestamp": datetime.datetime.now(tz=datetime.UTC).isoformat(timespec="milliseconds"),
                "event": "feature_flag.toggled",
                "flag_key": key,
                "previous_state": previous.enabled,
                "new_state": current.enabled,
                "previous_flow": previous.flow,
                "new_flow": current.flow,
                "reason": reason,
            }
        )
        return current

    def clear_overrides(self) -> None:
        """Remove overrides em memória, retornando ao controle do FlagSmith / Ambiente."""
        self._overrides.clear()

    def audit_history(self) -> list[dict[str, Any]]:
        """Retorna o histórico auditável de comutações e rollbacks."""
        return list(self._audit_history)

    def _fetch_from_flagsmith(self, key: str) -> bool | None:
        """Consulta a API HTTP v1 do FlagSmith (/flags/) com fallback silencioso."""
        if not self._env_key:
            return None
        started = time.perf_counter()
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                response = client.get(
                    f"{self._api_url}/flags/",
                    headers={
                        "X-Environment-Key": self._env_key,
                        "Accept": "application/json",
                    },
                )
                if response.status_code != 200:
                    return None
                flags_payload = response.json()
                if not isinstance(flags_payload, list):
                    return None
                for item in flags_payload:
                    feature = item.get("feature") or {}
                    name = feature.get("name") or item.get("name")
                    if name:
                        self._remote_cache[str(name)] = bool(item.get("enabled", False))
                return self._remote_cache.get(key)
        except Exception:
            # Fallback determinístico garantido se FlagSmith estiver offline
            return None
        finally:
            _ = (time.perf_counter() - started) * 1000

    def evaluate(self, key: str) -> FlagEvaluation:
        """Avalia o estado atual da flag e retorna metadados de roteamento."""
        started = time.perf_counter()
        if key not in DEFAULT_FLAGS:
            raise KeyError(f"Feature flag não registrada: {key}")

        definition: FeatureFlagDefinition = DEFAULT_FLAGS[key]
        source = "default"
        enabled = definition.default_enabled

        if key in self._overrides:
            enabled = self._overrides[key]
            source = "runtime_override"
        else:
            remote_val = self._fetch_from_flagsmith(key)
            if remote_val is not None:
                enabled = remote_val
                source = "flagsmith"
            elif definition.env_var in os.environ:
                enabled = _parse_bool(
                    os.getenv(definition.env_var),
                    default=definition.default_enabled,
                )
                source = "environment"

        flow = "modern" if enabled else "legacy"
        target = definition.modern_target if enabled else definition.legacy_target
        elapsed_ms = round((time.perf_counter() - started) * 1000, 3)

        return FlagEvaluation(
            key=key,
            enabled=enabled,
            source=source,
            flow=flow,
            target=target,
            evaluated_at=datetime.datetime.now(tz=datetime.UTC).isoformat(timespec="milliseconds"),
            evaluation_ms=elapsed_ms,
            env_var=definition.env_var,
            scope=definition.scope,
        )

    def evaluate_all(self) -> dict[str, dict[str, Any]]:
        """Avalia todas as feature flags registradas para o backend e frontend."""
        return {key: self.evaluate(key).to_dict() for key in DEFAULT_FLAGS}

    def frontend_bootstrap_payload(self, *, user_id: str = "anonymous", session_valid: bool = True) -> dict[str, Any]:
        """Gera o payload JSON consumido pela SPA/Frontend para comutação de UI."""
        evaluations = self.evaluate_all()
        return {
            "schema_version": "1.0",
            "provider": "flagsmith+env-fallback",
            "flagsmith_configured": bool(self._env_key),
            "user_context": {
                "user_id": user_id,
                "session_valid": session_valid,
            },
            "flags": {
                k: {
                    "enabled": v["enabled"],
                    "flow": v["flow"],
                    "source": v["source"],
                    "target": v["target"],
                }
                for k, v in evaluations.items()
            },
            "ui_components": {
                "ocr_badge": (
                    "Microsserviço FastAPI OCR (v1.0)"
                    if evaluations["ff_ocr_microservice"]["enabled"]
                    else "Monólito Tesseract Legado"
                ),
                "search_bar_mode": (
                    "Busca Híbrida/Microsserviço (FastAPI Search)"
                    if evaluations["ff_search_microservice"]["enabled"]
                    else "Busca SQL/Tantivy Legada (Django)"
                ),
                "document_viewer_mode": (
                    "Visualizador Moderno Enriquecido (SHA-256 + Confiança OCR)"
                    if evaluations["ff_view_microservice"]["enabled"]
                    else "Visualizador Clássico do Monólito"
                ),
            },
        }
