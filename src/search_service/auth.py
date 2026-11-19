"""Autenticação de serviço para as operações de indexação e busca."""

from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import Depends
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.security import HTTPBearer

from search_service.config import Settings

# The scheme name appears in the OpenAPI document (components.securitySchemes).
bearer = HTTPBearer(
    auto_error=False,
    scheme_name="bearerAuth",
    description=(
        "Service token shared with the monolith (SEARCH_SERVICE_TOKEN), sent as "
        "`Authorization: Bearer <token>`."
    ),
)


def require_service_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> None:
    configured_token = Settings.from_env().api_token
    if not configured_token:
        raise HTTPException(
            status_code=503, detail="Search Service sem token configurado."
        )
    supplied_token = credentials.credentials if credentials else ""
    if not hmac.compare_digest(supplied_token, configured_token):
        raise HTTPException(status_code=401, detail="Token ausente ou inválido.")
