"""Pacote de Feature Toggles & Roteamento Híbrido (Strangler Fig Pattern).

Suporta integração com FlagSmith (HTTP API v1) com fallback determinístico
para variáveis de ambiente (Docker Compose / 12-Factor App) e estado em memória
para ensaios de rollback e testes E2E automatizados.
"""

from prototype.toggles.client import FeatureFlagClient
from prototype.toggles.client import FlagEvaluation
from prototype.toggles.definitions import DEFAULT_FLAGS
from prototype.toggles.definitions import FeatureFlagDefinition
from prototype.toggles.router import HybridMigrationGateway

__all__ = [
    "DEFAULT_FLAGS",
    "FeatureFlagClient",
    "FeatureFlagDefinition",
    "FlagEvaluation",
    "HybridMigrationGateway",
]
