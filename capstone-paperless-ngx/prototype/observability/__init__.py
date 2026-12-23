"""Observabilidade centralizada: Logs Estruturados JSON e Coletor de Métricas.

Atende ao critério 2 e 4 da Atividade #2:
- Logs estruturados JSON contendo obrigatoriamente:
  ``timestamp``, ``correlation_id``, ``request_id``, ``service``,
  ``feature_flag_state``, ``flow`` (``legacy`` vs ``modern``),
  ``status_code``, ``duration_ms``, ``error``.
- Coleta e consolidação de métricas de latência (p50, p95, p99, média, min, max),
  contagem/taxa de erro e temporização por etapa/fluxo, comparando cenários com
  toggles ativos, desativados e durante o rollback.
"""

from __future__ import annotations

import datetime
import json
import math
import threading
import uuid
from collections import defaultdict
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class StructuredLogRecord:
    """Registro de log estruturado padronizado da arquitetura híbrida."""

    timestamp: str
    correlation_id: str
    request_id: str
    service: str
    operation: str
    feature_flag_key: str
    feature_flag_state: bool
    flow: str  # "modern" | "legacy" | "fallback-legacy"
    status_code: int
    duration_ms: float
    error: str | None = None
    phase: str = "normal"  # "modern_active" | "degraded_fault" | "rollback_legacy" | "recovery"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "timestamp": self.timestamp,
            "correlation_id": self.correlation_id,
            "request_id": self.request_id,
            "service": self.service,
            "operation": self.operation,
            "feature_flag_key": self.feature_flag_key,
            "feature_flag_state": self.feature_flag_state,
            "flow": self.flow,
            "status_code": self.status_code,
            "duration_ms": round(self.duration_ms, 2),
            "error": self.error,
            "phase": self.phase,
        }
        if self.metadata:
            payload["metadata"] = self.metadata
        return payload

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return round(sorted_values[0], 2)
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    low = int(math.floor(rank))
    high = int(math.ceil(rank))
    weight = rank - low
    val = sorted_values[low] * (1.0 - weight) + sorted_values[high] * weight
    return round(val, 2)


class ObservabilityRecorder:
    """Coletor thread-safe de logs estruturados e histogramas de latência/erros."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._logs: list[StructuredLogRecord] = []

    def record(
        self,
        *,
        service: str,
        operation: str,
        feature_flag_key: str,
        feature_flag_state: bool,
        flow: str,
        status_code: int,
        duration_ms: float,
        correlation_id: str | None = None,
        request_id: str | None = None,
        error: str | None = None,
        phase: str = "modern_active",
        metadata: dict[str, Any] | None = None,
    ) -> StructuredLogRecord:
        corr_id = correlation_id or f"corr-{uuid.uuid4().hex[:12]}"
        req_id = request_id or f"req-{uuid.uuid4().hex[:12]}"
        entry = StructuredLogRecord(
            timestamp=datetime.datetime.now(tz=datetime.UTC).isoformat(timespec="milliseconds"),
            correlation_id=corr_id,
            request_id=req_id,
            service=service,
            operation=operation,
            feature_flag_key=feature_flag_key,
            feature_flag_state=feature_flag_state,
            flow=flow,
            status_code=status_code,
            duration_ms=round(duration_ms, 2),
            error=error,
            phase=phase,
            metadata=metadata or {},
        )
        with self._lock:
            self._logs.append(entry)
        return entry

    def logs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [entry.to_dict() for entry in self._logs]

    def clear(self) -> None:
        with self._lock:
            self._logs.clear()

    def export_jsonl(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            lines = [entry.to_json() for entry in self._logs]
        path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")

    def summarize(self) -> dict[str, Any]:
        """Consolida métricas de latência (p50/p95/p99/média), taxa de erro e distribuição por fluxo/fase."""
        with self._lock:
            snapshot = list(self._logs)

        by_operation: dict[str, list[StructuredLogRecord]] = defaultdict(list)
        by_phase_and_flow: dict[str, list[StructuredLogRecord]] = defaultdict(list)

        for item in snapshot:
            by_operation[f"{item.operation} [{item.flow}]"].append(item)
            by_phase_and_flow[f"{item.phase}::{item.flow}"].append(item)

        def _compute_bucket(records: list[StructuredLogRecord]) -> dict[str, Any]:
            durations = sorted(r.duration_ms for r in records)
            total = len(records)
            errors = [r for r in records if r.status_code >= 400]
            fallbacks = [r for r in records if r.status_code < 400 and r.error is not None]
            err_count = len(errors)
            avg_ms = round(sum(durations) / total, 2) if total else 0.0
            return {
                "total_requests": total,
                "success_count": total - err_count,
                "error_count": err_count,
                "recovered_fallback_count": len(fallbacks),
                "error_rate_pct": round((err_count / total) * 100.0, 2) if total else 0.0,
                "latency_ms": {
                    "min": round(durations[0], 2) if durations else 0.0,
                    "p50": _percentile(durations, 50),
                    "p95": _percentile(durations, 95),
                    "p99": _percentile(durations, 99),
                    "avg": avg_ms,
                    "max": round(durations[-1], 2) if durations else 0.0,
                },
            }

        return {
            "generated_at": datetime.datetime.now(tz=datetime.UTC).isoformat(timespec="milliseconds"),
            "overall": _compute_bucket(snapshot),
            "by_operation_and_flow": {
                key: _compute_bucket(recs) for key, recs in sorted(by_operation.items())
            },
            "by_phase_and_flow": {
                key: _compute_bucket(recs) for key, recs in sorted(by_phase_and_flow.items())
            },
        }
