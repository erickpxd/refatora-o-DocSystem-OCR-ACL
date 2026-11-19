"""Contract tests: the static OpenAPI document matches the implementation.

The hand-maintained ``openapi.yaml`` is the published contract; these tests
compare it against the schema FastAPI generates from the route signatures, so
a parameter added, renamed, retyped or re-defaulted without updating the
contract fails the suite.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import yaml
from fastapi.testclient import TestClient

from search_service.domain.models import SearchDocument
from search_service.domain.models import TagRef
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.interfaces.routes import SearchResponse
from search_service.main import app

HEADERS = {"Authorization": "Bearer test-search-token"}
QUERY_PATH = "/api/v1/search/query"
STATIC_OPENAPI = Path(__file__).resolve().parent.parent / "openapi.yaml"

QUERY_PARAMETERS = {
    "q",
    "limit",
    "offset",
    "tags",
    "tags_match",
    "correspondent",
    "document_type",
    "created_after",
    "created_before",
    "title_only",
}
RESULT_REQUIRED_FIELDS = {"document_id", "title", "score", "snippet"}
HIGHLIGHT_FIELDS = {
    "highlights",
    "title_html",
    "snippet_html",
    "matched_fields",
}
FILTER_ECHO_FIELDS = {
    "tags",
    "correspondent",
    "document_type",
    "created",
    "added",
    "modified",
    "owner_id",
}


def _generated() -> dict[str, Any]:
    return TestClient(app).get("/openapi.json").json()


def _static() -> dict[str, Any]:
    return yaml.safe_load(STATIC_OPENAPI.read_text(encoding="utf-8"))


def _normalize_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Drops cosmetic keys and collapses ``anyOf``-null into ``nullable``."""
    if "$ref" in schema:
        return dict(schema)
    normalized = {
        key: value
        for key, value in schema.items()
        if key not in ("title", "description")
    }
    variants = normalized.pop("anyOf", None)
    if variants is not None:
        non_null = [variant for variant in variants if variant.get("type") != "null"]
        assert len(non_null) == 1, f"unexpected anyOf: {variants}"
        normalized.update(non_null[0])
        normalized["nullable"] = True
    if isinstance(normalized.get("items"), dict):
        normalized["items"] = _normalize_schema(normalized["items"])
    if isinstance(normalized.get("properties"), dict):
        normalized["properties"] = {
            name: _normalize_schema(prop)
            for name, prop in normalized["properties"].items()
        }
    return normalized


def _normalize_parameters(parameters: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        param["name"]: {
            "in": param["in"],
            "required": param.get("required", False),
            "description": (param.get("description") or "").strip(),
            "schema": _normalize_schema(param["schema"]),
        }
        for param in parameters
    }


def test_static_documentation_covers_every_query_parameter() -> None:
    generated = _normalize_parameters(
        _generated()["paths"][QUERY_PATH]["get"]["parameters"]
    )
    static = _normalize_parameters(_static()["paths"][QUERY_PATH]["get"]["parameters"])

    assert set(static) == QUERY_PARAMETERS
    assert static == generated


def test_static_documentation_pins_defaults_and_enums() -> None:
    parameters = {
        param["name"]: param
        for param in _static()["paths"][QUERY_PATH]["get"]["parameters"]
    }

    assert parameters["q"]["required"] is True
    assert parameters["q"]["schema"]["minLength"] == 1
    assert parameters["limit"]["schema"] == {
        "type": "integer",
        "minimum": 1,
        "maximum": 100,
        "default": 10,
    }
    assert parameters["offset"]["schema"] == {
        "type": "integer",
        "minimum": 0,
        "default": 0,
    }
    assert parameters["tags"]["schema"] == {
        "type": "array",
        "items": {"type": "string"},
        "nullable": True,
    }
    assert parameters["tags_match"]["schema"]["enum"] == ["all", "any"]
    assert parameters["tags_match"]["schema"]["default"] == "all"
    assert parameters["title_only"]["schema"] == {
        "type": "boolean",
        "default": False,
    }
    for name in ("created_after", "created_before"):
        assert parameters[name]["schema"] == {
            "type": "string",
            "format": "date",
            "nullable": True,
        }
    for name in ("correspondent", "document_type"):
        assert parameters[name]["schema"]["type"] == "string"
        assert parameters[name]["schema"]["nullable"] is True


def test_static_documentation_explains_and_semantics() -> None:
    static_description = _static()["paths"][QUERY_PATH]["get"]["description"].strip()
    generated_description = _generated()["paths"][QUERY_PATH]["get"][
        "description"
    ].strip()

    assert static_description == generated_description
    assert "AND semantics" in static_description


def test_result_schemas_match_the_implementation() -> None:
    static = _static()["components"]["schemas"]
    generated = _generated()["components"]["schemas"]

    for name in (
        "SearchResponse",
        "SearchResult",
        "TagReference",
        "Highlights",
        "HighlightRange",
    ):
        assert name in static, f"{name} missing from openapi.yaml"
        assert _normalize_schema(static[name]) == _normalize_schema(generated[name])

    result = static["SearchResult"]
    assert set(result["required"]) == RESULT_REQUIRED_FIELDS
    assert RESULT_REQUIRED_FIELDS <= set(result["properties"])
    assert FILTER_ECHO_FIELDS <= set(result["properties"])
    assert HIGHLIGHT_FIELDS <= set(result["properties"])


BULK_PATH = "/api/v1/search/index/bulk"


def test_bulk_endpoint_is_documented_like_the_implementation() -> None:
    static = _static()["paths"][BULK_PATH]["post"]
    generated = _generated()["paths"][BULK_PATH]["post"]

    assert static["description"].strip() == generated["description"].strip()
    assert static["security"]
    assert set(static["responses"]) == {"200", "401", "413", "422"}
    assert {"200", "413", "422"} <= set(generated["responses"])
    for status in ("200", "413"):
        assert (
            static["responses"][status]["content"]["application/json"]["schema"]
            == generated["responses"][status]["content"]["application/json"]["schema"]
        ), status
    assert static["requestBody"]["required"] is True
    assert (
        static["requestBody"]["content"]["application/json"]["schema"]
        == generated["requestBody"]["content"]["application/json"]["schema"]
    )


def test_bulk_schemas_match_the_implementation() -> None:
    static = _static()["components"]["schemas"]
    generated = _generated()["components"]["schemas"]

    for name in ("BulkItemResult", "BulkIndexResponse"):
        assert _normalize_schema(static[name]) == _normalize_schema(generated[name])

    # The static contract names the item schema IndexDocumentRequest, the
    # implementation calls the same model IndexRequest.
    request = _normalize_schema(generated["BulkIndexRequest"])
    request["properties"]["documents"]["items"] = {
        "$ref": "#/components/schemas/IndexDocumentRequest"
    }
    assert _normalize_schema(static["BulkIndexRequest"]) == request
    assert set(static["IndexDocumentRequest"]["properties"]) == set(
        generated["IndexRequest"]["properties"]
    )
    assert set(static["IndexDocumentRequest"]["required"]) == set(
        generated["IndexRequest"]["required"]
    )
    assert static["BulkIndexRequest"]["properties"]["documents"]["minItems"] == 1
    assert static["BulkItemResult"]["properties"]["status"]["enum"] == [
        "indexed",
        "failed",
    ]


EVENTS_PATH = "/api/v1/search/events"


def _with_static_ref_names(schema: dict[str, Any]) -> dict[str, Any]:
    """The implementation names the item model IndexRequest, the contract
    IndexDocumentRequest; rename so the two can be compared."""
    text = json.dumps(schema).replace(
        "schemas/IndexRequest", "schemas/IndexDocumentRequest"
    )
    return json.loads(text)


def test_events_endpoint_is_documented_like_the_implementation() -> None:
    static = _static()["paths"][EVENTS_PATH]["post"]
    generated = _generated()["paths"][EVENTS_PATH]["post"]

    assert static["description"].strip() == generated["description"].strip()
    assert static["security"]
    assert set(static["responses"]) == {"200", "401", "422"}
    assert {"200", "422"} <= set(generated["responses"])
    assert (
        static["responses"]["200"]["content"]["application/json"]["schema"]
        == generated["responses"]["200"]["content"]["application/json"]["schema"]
    )
    assert static["requestBody"]["required"] is True
    assert (
        static["requestBody"]["content"]["application/json"]["schema"]
        == generated["requestBody"]["content"]["application/json"]["schema"]
    )


def test_event_schemas_match_the_implementation() -> None:
    static = _static()["components"]["schemas"]
    generated = _generated()["components"]["schemas"]

    for name in ("ChangeEventRequest", "ChangeEventResponse"):
        assert _normalize_schema(static[name]) == _normalize_schema(
            _with_static_ref_names(generated[name])
        ), name

    assert static["ChangeEventRequest"]["properties"]["type"]["enum"] == [
        "document.created",
        "document.updated",
        "document.deleted",
    ]
    assert static["ChangeEventResponse"]["properties"]["result"]["enum"] == [
        "applied",
        "ignored",
    ]
    assert set(static["ChangeEventRequest"]["required"]) == {
        "type",
        "document_id",
        "version",
    }


RECONCILE_PATH = "/api/v1/search/reconcile"


def test_reconcile_endpoint_is_documented_like_the_implementation() -> None:
    static = _static()["paths"][RECONCILE_PATH]["get"]
    generated = _generated()["paths"][RECONCILE_PATH]["get"]

    assert static["description"].strip() == generated["description"].strip()
    assert static["security"]
    assert set(static["responses"]) == {"200", "401", "422"}
    assert (
        static["responses"]["200"]["content"]["application/json"]["schema"]
        == generated["responses"]["200"]["content"]["application/json"]["schema"]
    )
    assert _normalize_parameters(static["parameters"]) == _normalize_parameters(
        generated["parameters"]
    )
    assert {p["name"] for p in static["parameters"]} == {
        "after",
        "limit",
        "include_deleted",
    }


def test_reconcile_schemas_match_the_implementation() -> None:
    static = _static()["components"]["schemas"]
    generated = _generated()["components"]["schemas"]

    for name in ("ProjectionItem", "ReconcileResponse"):
        assert _normalize_schema(static[name]) == _normalize_schema(generated[name])


def test_static_documentation_matches_the_generated_version() -> None:
    assert _static()["info"]["version"] == _generated()["info"]["version"]


def test_endpoint_accepts_every_documented_parameter(tmp_path) -> None:
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    asyncio.run(
        routes.repo.index(
            SearchDocument(
                document_id="doc-1",
                title="Contrato de fornecimento",
                content="Contrato assinado pela empresa",
                tags=[TagRef(id=12, name="fiscal")],
                correspondent="Globex Indústria",
                document_type="Fatura",
                created="2026-01-02",
                added="2026-01-03T09:00:00Z",
                modified="2026-01-04T12:00:00Z",
                owner_id=4,
            )
        )
    )
    client = TestClient(app)

    response = client.get(
        QUERY_PATH,
        headers=HEADERS,
        params={
            "q": "contrato",
            "limit": 5,
            "offset": 0,
            "tags": ["fiscal"],
            "tags_match": "all",
            "correspondent": "Globex Indústria",
            "document_type": "Fatura",
            "created_after": "2026-01-01",
            "created_before": "2026-12-31",
            "title_only": "false",
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    SearchResponse.model_validate(payload)
    assert payload["total"] == 1
    assert payload["results"][0]["document_id"] == "doc-1"


def test_values_outside_the_documented_contract_are_rejected(tmp_path) -> None:
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    client = TestClient(app)
    outside_contract = [
        {"q": "contrato", "tags_match": "maybe"},  # outside the enum
        {"q": "contrato", "created_after": "02/01/2026"},  # not a date
        {"q": "contrato", "created_before": "2026-13-45"},  # not a date
        {"q": "contrato", "limit": "0"},  # below minimum
        {"q": "contrato", "limit": "101"},  # above maximum
        {"q": "contrato", "offset": "-1"},  # below minimum
        {"q": "contrato", "offset": "abc"},  # not an integer
        {"limit": "10"},  # required parameter missing
    ]

    for params in outside_contract:
        response = client.get(QUERY_PATH, headers=HEADERS, params=params)
        assert response.status_code == 422, params
