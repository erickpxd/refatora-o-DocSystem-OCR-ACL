"""Cliente HTTP síncrono usado pelo worker Celery do Paperless-ngx."""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
from pydantic import ValidationError

from paperless_ocr_acl.config import AclSettings
from paperless_ocr_acl.contracts import CONTRACT_VERSION
from paperless_ocr_acl.contracts import OcrOptions
from paperless_ocr_acl.contracts import OcrResult


class AclClientError(RuntimeError):
    """Erro base sanitizado da chamada à ACL."""


class AclTimeoutError(AclClientError):
    pass


class AclServiceUnavailableError(AclClientError):
    pass


class AclAuthenticationError(AclClientError):
    pass


class AclResponseError(AclClientError):
    pass


class OcrAclClient:
    def __init__(
        self,
        settings: AclSettings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._settings = settings
        timeout = httpx.Timeout(
            settings.timeout_seconds,
            connect=settings.connect_timeout_seconds,
        )
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def process(self, document_path: Path, options: OcrOptions) -> OcrResult:
        input_sha256 = _sha256(document_path)
        headers = {
            "Authorization": f"Bearer {self._settings.token}",
            "X-Contract-Version": CONTRACT_VERSION,
            "X-Request-ID": options.request_id,
            "Accept": "application/json, application/problem+json",
        }

        try:
            with document_path.open("rb") as document:
                response = self._client.post(
                    self._settings.endpoint,
                    headers=headers,
                    data={"options": options.model_dump_json()},
                    files={
                        "file": (
                            options.filename,
                            document,
                            options.mime_type,
                        ),
                    },
                )
        except httpx.TimeoutException as exc:
            raise AclTimeoutError("Timeout ao chamar o serviço OCR.") from exc
        except httpx.RequestError as exc:
            raise AclServiceUnavailableError(
                "Serviço OCR indisponível ou inacessível.",
            ) from exc

        if response.status_code in {401, 403}:
            raise AclAuthenticationError("Autenticação do serviço OCR recusada.")
        if response.status_code >= 500:
            raise AclServiceUnavailableError(
                f"Serviço OCR respondeu com HTTP {response.status_code}.",
            )
        if response.status_code != 200:
            raise AclResponseError(
                f"Serviço OCR respondeu com HTTP {response.status_code}.",
            )
        media_type = response.headers.get("content-type", "").split(";", 1)[0]
        if media_type != "application/json":
            raise AclResponseError(
                "Serviço OCR respondeu com Content-Type incompatível.",
            )
        if len(response.content) > self._settings.max_response_bytes:
            raise AclResponseError("Resposta do serviço OCR excedeu o limite.")

        try:
            result = OcrResult.model_validate_json(response.content)
        except (ValidationError, ValueError) as exc:
            raise AclResponseError("Resposta do serviço OCR é inválida.") from exc

        if result.request_id != options.request_id:
            raise AclResponseError("request_id divergente na resposta OCR.")
        if result.input_sha256 != input_sha256:
            raise AclResponseError("Checksum de entrada divergente na resposta OCR.")

        return result


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

