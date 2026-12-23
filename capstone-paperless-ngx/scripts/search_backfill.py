#!/usr/bin/env python3
"""Backfill idempotente Paperless API -> Search Service.

O Paperless continua sendo a fonte de verdade. O script usa somente APIs
versionadas, preserva o ID legado como ``document_id`` e grava um manifesto
JSONL para que apenas as projeções desta execução possam ser revertidas.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any


class ApiResponseError(RuntimeError):
    def __init__(self, message: str, *, status: int, code: str | None):
        super().__init__(message)
        self.status = status
        self.code = code


class ApiClient:
    def __init__(self, base_url: str, token: str, auth_scheme: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.auth_scheme = auth_scheme

    def request(
        self,
        method: str,
        path_or_url: str,
        payload: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any] | None]:
        url = (
            path_or_url
            if path_or_url.startswith(("http://", "https://"))
            else f"{self.base_url}{path_or_url}"
        )
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {
            "Authorization": f"{self.auth_scheme} {self.token}",
            "Accept": "application/json",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            detail = raw.decode(errors="replace")
            try:
                error = json.loads(detail)
            except ValueError:
                error = None
            code = error.get("code") if isinstance(error, dict) else None
            raise ApiResponseError(
                f"{method} {url} retornou HTTP {exc.code}: {detail}",
                status=exc.code,
                code=code,
            ) from exc


def iter_paperless_results(
    client: ApiClient,
    endpoint: str,
    page_size: int = 100,
) -> Iterator[dict[str, Any]]:
    next_url: str | None = f"{endpoint}?page_size={page_size}"
    while next_url:
        status, body = client.request("GET", next_url)
        if (
            status != 200
            or not isinstance(body, dict)
            or not isinstance(body.get("results"), list)
        ):
            raise RuntimeError(f"Resposta incompatível do endpoint {endpoint}.")
        yield from body["results"]
        next_value = body.get("next")
        next_url = str(next_value) if next_value else None


def iter_paperless_documents(
    client: ApiClient, page_size: int = 100
) -> Iterator[dict[str, Any]]:
    yield from iter_paperless_results(client, "/api/documents/", page_size)


def load_tag_names(client: ApiClient, page_size: int = 100) -> dict[str, str]:
    return {
        str(tag["id"]): str(tag["name"])
        for tag in iter_paperless_results(client, "/api/tags/", page_size)
        if tag.get("id") is not None and tag.get("name")
    }


def to_search_payload(
    document: dict[str, Any],
    tag_names: dict[str, str] | None = None,
) -> dict[str, Any]:
    document_id = document.get("id")
    title = document.get("title")
    if document_id is None or not isinstance(title, str) or not title:
        raise ValueError("Documento sem id ou title válido.")
    raw_tags = document.get("tags") or []
    return {
        "document_id": str(document_id),
        "title": title,
        "content": str(document.get("content") or ""),
        "tags": [(tag_names or {}).get(str(tag), str(tag)) for tag in raw_tags],
    }


def run_backfill(
    documents: Iterable[dict[str, Any]],
    search_client: ApiClient,
    manifest: Path,
    *,
    dry_run: bool,
    tag_names: dict[str, str] | None = None,
) -> dict[str, int]:
    counts = {"read": 0, "indexed": 0, "failed": 0}
    manifest_handle = None if dry_run else manifest.open("a", encoding="utf-8")
    try:
        for document in documents:
            counts["read"] += 1
            try:
                payload = to_search_payload(document, tag_names)
                if not dry_run:
                    status, _ = search_client.request(
                        "POST", "/api/v1/search/index", payload
                    )
                    if status != 200:
                        raise RuntimeError(f"Indexação retornou HTTP {status}.")
                    assert manifest_handle is not None
                    manifest_handle.write(
                        json.dumps({"document_id": payload["document_id"]}) + "\n"
                    )
                    manifest_handle.flush()
                counts["indexed"] += 1
            except (RuntimeError, ValueError):
                counts["failed"] += 1
    finally:
        if manifest_handle is not None:
            manifest_handle.close()
    return counts


def run_rollback(search_client: ApiClient, manifest: Path) -> dict[str, int]:
    ids = {
        str(json.loads(line)["document_id"])
        for line in manifest.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    counts = {"requested": len(ids), "removed": 0, "failed": 0}
    for document_id in sorted(ids):
        try:
            status, _ = search_client.request(
                "DELETE",
                f"/api/v1/search/index/{urllib.parse.quote(document_id, safe='')}",
            )
            if status != 204:
                raise RuntimeError(f"Exclusão retornou HTTP {status}.")
            counts["removed"] += 1
        except ApiResponseError as exc:
            if (exc.status, exc.code) != (404, "document_not_found"):
                counts["failed"] += 1
        except RuntimeError:
            counts["failed"] += 1
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Aplica o backfill; sem esta flag executa dry-run.",
    )
    parser.add_argument(
        "--rollback",
        action="store_true",
        help="Remove do Search os IDs registrados no manifesto.",
    )
    parser.add_argument(
        "--manifest", type=Path, default=Path("search-backfill-manifest.jsonl")
    )
    parser.add_argument("--page-size", type=int, default=100)
    args = parser.parse_args()

    paperless_url = os.getenv("PAPERLESS_URL", "http://localhost:8000")
    paperless_token = os.getenv("PAPERLESS_API_TOKEN", "")
    search_url = os.getenv("SEARCH_SERVICE_URL", "http://localhost:8002")
    search_token = os.getenv("SEARCH_SERVICE_TOKEN", "")
    if not search_token or (not args.rollback and not paperless_token):
        print("Configure SEARCH_SERVICE_TOKEN e PAPERLESS_API_TOKEN.", file=sys.stderr)
        return 2

    search_client = ApiClient(search_url, search_token, "Bearer")
    if args.rollback:
        if not args.manifest.is_file():
            print(f"Manifesto não encontrado: {args.manifest}", file=sys.stderr)
            return 2
        counts = run_rollback(search_client, args.manifest)
    else:
        paperless_client = ApiClient(paperless_url, paperless_token, "Token")
        documents = iter_paperless_documents(paperless_client, args.page_size)
        tag_names = load_tag_names(paperless_client, args.page_size)
        counts = run_backfill(
            documents,
            search_client,
            args.manifest,
            dry_run=not args.apply,
            tag_names=tag_names,
        )

    print(json.dumps(counts, sort_keys=True))
    return 1 if counts.get("failed") else 0


if __name__ == "__main__":
    raise SystemExit(main())
