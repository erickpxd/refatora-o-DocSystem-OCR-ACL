"""Configuração do Search Service por variáveis de ambiente."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Settings:
    api_token: str
    database_path: str

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            api_token=os.getenv("SEARCH_SERVICE_TOKEN", ""),
            database_path=os.getenv("SEARCH_SERVICE_DB_PATH", "/tmp/paperless-search/search.db"),
        )
