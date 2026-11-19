"""OpenAPI contract: the app is the source of truth, ``openapi.yaml`` its copy.

Two kinds of protection live here:

* ``test_openapi_yaml_is_generated_from_the_app`` fails whenever the committed
  file differs from what the app generates, so a route, status code, security
  scheme or schema constraint can never change without the file following
  (``make openapi`` regenerates it).
* The pinned tests spell the *intended* contract out as literals. Because the
  file is generated, regenerating blindly would make the first test pass again;
  these tests are what notice a limit that was weakened, an auth outcome that
  was dropped or an endpoint that was removed, and force the change to be made
  on purpose.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from search_service.config import DEFAULT_BULK_MAX_BYTES
from search_service.config import DEFAULT_BULK_MAX_ITEMS
from search_service.main import app

SPEC_FILE = Path(__file__).resolve().parent.parent / "openapi.yaml"

HEALTH = ("get", "/health")
METRICS = ("get", "/metrics")
INDEX = ("post", "/api/v1/search/index")
BULK = ("post", "/api/v1/search/index/bulk")
EVENTS = ("post", "/api/v1/search/events")
RECONCILE = ("get", "/api/v1/search/reconcile")
DELETE = ("delete", "/api/v1/search/index/{document_id}")
QUERY = ("get", "/api/v1/search/query")

# Every operation and the exact set of status codes it documents.
EXPECTED_OPERATIONS: dict[tuple[str, str], set[str]] = {
    HEALTH: {"200", "503"},
    METRICS: {"200", "404"},
    INDEX: {"200", "401", "403", "413", "414", "429", "422", "503"},
    BULK: {"200", "401", "403", "413", "414", "429", "422", "503"},
    EVENTS: {"200", "401", "403", "413", "414", "429", "422", "503"},
    RECONCILE: {"200", "401", "403", "414", "429", "422", "503"},
    DELETE: {"204", "401", "403", "404", "414", "429", "422", "503"},
    QUERY: {"200", "401", "403", "414", "429", "422", "503"},
}
PUBLIC_OPERATIONS = {HEALTH, METRICS}


def _generated() -> dict[str, Any]:
    document: dict[str, Any] = TestClient(app).get("/openapi.json").json()
    return document


def _static() -> dict[str, Any]:
    document: dict[str, Any] = yaml.safe_load(SPEC_FILE.read_text(encoding="utf-8"))
    return document


def _differences(left: Any, right: Any, path: str = "") -> list[str]:
    """Human-readable list of where two JSON-like documents differ."""
    if isinstance(left, dict) and isinstance(right, dict):
        found: list[str] = []
        for key in sorted(set(left) | set(right), key=str):
            where = f"{path}/{key}"
            if key not in left:
                found.append(f"{where}: only in the app")
            elif key not in right:
                found.append(f"{where}: only in openapi.yaml")
            else:
                found.extend(_differences(left[key], right[key], where))
        return found
    return [] if left == right else [f"{path}: openapi.yaml={left!r} app={right!r}"]


def _operation(method: str, path: str) -> dict[str, Any]:
    operation: dict[str, Any] = _static()["paths"][path][method]
    return operation


def _schema(name: str) -> dict[str, Any]:
    schema: dict[str, Any] = _static()["components"]["schemas"][name]
    return schema


def _parameters(method: str, path: str) -> dict[str, dict[str, Any]]:
    return {p["name"]: p for p in _operation(method, path).get("parameters", [])}


def _constraints(schema: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {key: schema[key] for key in keys if key in schema}


# -- the app is the single source of truth ------------------------------------


def test_openapi_yaml_is_generated_from_the_app() -> None:
    drift = _differences(_static(), _generated())

    assert not drift, (
        "openapi.yaml no longer matches the application's OpenAPI document. "
        "Run `make openapi` and commit the result.\n  " + "\n  ".join(drift[:15])
    )


def test_the_served_document_is_the_one_the_app_builds() -> None:
    assert _generated() == json.loads(json.dumps(app.openapi()))


def test_every_documented_reference_resolves() -> None:
    spec = _static()
    text = json.dumps(spec)
    references = {
        part.split('"')[0] for part in text.split('"$ref": "')[1:]
    }  # e.g. #/components/schemas/IndexRequest

    for reference in references:
        node: Any = spec
        for key in reference.removeprefix("#/").split("/"):
            assert key in node, f"dangling $ref {reference}"
            node = node[key]


# -- paths, methods and status codes -------------------------------------------


def test_documented_operations_and_status_codes_are_the_pinned_ones() -> None:
    documented = {
        (method, path): set(operation["responses"])
        for path, item in _static()["paths"].items()
        for method, operation in item.items()
    }

    assert documented == EXPECTED_OPERATIONS


def test_every_operation_has_a_summary_and_unique_operation_id() -> None:
    operations = [
        operation for item in _static()["paths"].values() for operation in item.values()
    ]

    assert all(operation.get("summary") for operation in operations)
    ids = [operation["operationId"] for operation in operations]
    assert len(ids) == len(set(ids))


# -- authentication outcomes ---------------------------------------------------


def test_security_scheme_is_a_named_bearer_token() -> None:
    schemes = _static()["components"]["securitySchemes"]

    assert set(schemes) == {"bearerAuth"}
    assert schemes["bearerAuth"]["type"] == "http"
    assert schemes["bearerAuth"]["scheme"] == "bearer"


# The scope each protected operation needs: reads vs everything that writes.
REQUIRED_SCOPE = {
    INDEX: "search:write",
    BULK: "search:write",
    EVENTS: "search:write",
    RECONCILE: "search:write",
    DELETE: "search:write",
    QUERY: "search:read",
}


@pytest.mark.parametrize(
    ("method", "path"), sorted(set(EXPECTED_OPERATIONS) - PUBLIC_OPERATIONS)
)
def test_protected_operations_require_a_scope_and_document_401_403_503(
    method: str, path: str
) -> None:
    operation = _operation(method, path)

    assert operation["security"] == [{"bearerAuth": [REQUIRED_SCOPE[(method, path)]]}]
    for status in ("401", "403", "503"):
        content = operation["responses"][status]["content"]
        # Problem details only: the service never answers these as plain JSON.
        assert content == {
            "application/problem+json": {
                "schema": {"$ref": "#/components/schemas/ProblemDetails"}
            }
        }
    for status in ("401", "403"):
        header = operation["responses"][status]["headers"]["WWW-Authenticate"]
        assert header["schema"] == {"type": "string"}
    assert "headers" not in operation["responses"]["503"]


def test_every_protected_operation_has_a_pinned_scope() -> None:
    assert set(REQUIRED_SCOPE) == set(EXPECTED_OPERATIONS) - PUBLIC_OPERATIONS


def test_problem_details_schema_is_rfc_9457_shaped() -> None:
    schema = _schema("ProblemDetails")

    assert schema["required"] == ["type", "title", "status", "detail"]
    assert {name: value["type"] for name, value in schema["properties"].items()} == {
        "type": "string",
        "title": "string",
        "status": "integer",
        "detail": "string",
    }


def test_metrics_is_public_text_and_documents_the_disabled_answer() -> None:
    operation = _operation(*METRICS)

    assert "security" not in operation
    assert operation["responses"]["200"]["content"] == {
        "text/plain; version=0.0.4; charset=utf-8": {"schema": {"type": "string"}}
    }
    assert "404" in operation["responses"]


def test_health_is_public_and_documents_the_degraded_answer() -> None:
    operation = _operation(*HEALTH)

    assert "security" not in operation
    for status in ("200", "503"):
        schema = operation["responses"][status]["content"]["application/json"]["schema"]
        assert schema == {"$ref": "#/components/schemas/HealthResponse"}


def test_error_bodies_use_the_documented_schemas() -> None:
    not_found = _operation(*DELETE)["responses"]["404"]
    too_large = _operation(*BULK)["responses"]["413"]
    validation = _operation(*QUERY)["responses"]["422"]

    for response in (not_found, too_large):
        schema = response["content"]["application/json"]["schema"]
        assert schema == {"$ref": "#/components/schemas/ErrorResponse"}
    validation_schema = validation["content"]["application/json"]["schema"]
    assert validation_schema == {"$ref": "#/components/schemas/HTTPValidationError"}
    assert set(_schema("ErrorResponse")["required"]) == {"code", "message"}


# -- general information -------------------------------------------------------


def test_info_and_servers_come_from_the_app() -> None:
    spec = _static()

    assert spec["openapi"].startswith("3.")
    assert spec["info"]["title"] == "Search Service"
    assert spec["info"]["version"] == app.version
    assert spec["servers"] == [{"url": "http://search-service:8002"}]


# -- field limits: request bodies ---------------------------------------------


def test_index_request_limits_are_pinned() -> None:
    properties = _schema("IndexRequest")["properties"]

    assert _constraints(properties["document_id"], "minLength", "maxLength") == {
        "minLength": 1,
        "maxLength": 128,
    }
    assert _constraints(properties["title"], "minLength", "maxLength") == {
        "minLength": 1,
        "maxLength": 512,
    }
    # ``content`` used to be unbounded.
    assert properties["content"]["maxLength"] == 5_000_000
    assert "minLength" not in properties["content"]
    assert properties["tags"]["maxItems"] == 100
    assert _constraints(
        _schema("TagPayload")["properties"]["name"], "minLength", "maxLength"
    ) == {
        "minLength": 1,
        "maxLength": 128,
    }
    for name, limit in {
        "correspondent": 256,
        "document_type": 256,
        "created": 32,
        "added": 64,
        "modified": 64,
    }.items():
        field = properties[name]
        bound = next(v for v in field.get("anyOf", [field]) if "maxLength" in v)
        assert bound["maxLength"] == limit, name
    assert set(_schema("IndexRequest")["required"]) == {
        "document_id",
        "title",
        "content",
    }


def test_event_request_limits_are_pinned() -> None:
    request = _schema("ChangeEventRequest")
    properties = request["properties"]

    assert set(request["required"]) == {"type", "document_id", "version"}
    assert properties["type"]["enum"] == [
        "document.created",
        "document.updated",
        "document.deleted",
    ]
    assert _constraints(properties["document_id"], "minLength", "maxLength") == {
        "minLength": 1,
        "maxLength": 128,
    }
    assert _constraints(properties["version"], "minLength", "maxLength") == {
        "minLength": 1,
        "maxLength": 64,
    }
    event_id = next(v for v in properties["event_id"]["anyOf"] if "maxLength" in v)
    assert event_id["maxLength"] == 128
    assert _schema("ChangeEventResponse")["properties"]["result"]["enum"] == [
        "applied",
        "ignored",
    ]


def test_bulk_limits_are_pinned_and_the_cap_is_documented() -> None:
    documents = _schema("BulkIndexRequest")["properties"]["documents"]

    assert documents["minItems"] == 1
    assert documents["items"] == {"$ref": "#/components/schemas/IndexRequest"}
    # The cap is a runtime setting: the spec states its name and default.
    assert documents["x-max-items-env"] == "SEARCH_BULK_MAX_ITEMS"
    assert documents["x-max-items-default"] == DEFAULT_BULK_MAX_ITEMS == 500
    description = _operation(*BULK)["description"]
    assert "SEARCH_BULK_MAX_ITEMS" in description
    assert str(DEFAULT_BULK_MAX_ITEMS) in description
    assert "SEARCH_BULK_MAX_BYTES" in description
    assert str(DEFAULT_BULK_MAX_BYTES) in description
    assert DEFAULT_BULK_MAX_BYTES == 10485760
    assert _schema("BulkItemResult")["properties"]["status"]["enum"] == [
        "indexed",
        "failed",
    ]
    assert set(_schema("BulkIndexResponse")["required"]) == {
        "total",
        "indexed",
        "failed",
        "results",
    }


# -- field limits: query and path parameters -----------------------------------


def test_query_parameter_limits_are_pinned() -> None:
    parameters = _parameters(*QUERY)

    assert set(parameters) == {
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
    assert parameters["q"]["required"] is True
    assert _constraints(parameters["q"]["schema"], "minLength", "maxLength") == {
        "minLength": 1,
        "maxLength": 512,
    }
    keys = ("type", "minimum", "maximum", "default")
    assert _constraints(parameters["limit"]["schema"], *keys) == {
        "type": "integer",
        "minimum": 1,
        "maximum": 100,
        "default": 10,
    }
    assert _constraints(parameters["offset"]["schema"], *keys) == {
        "type": "integer",
        "minimum": 0,
        "default": 0,
    }
    tags = next(
        v for v in parameters["tags"]["schema"]["anyOf"] if v.get("type") == "array"
    )
    assert tags["maxItems"] == 50
    assert tags["items"]["maxLength"] == 128
    assert parameters["tags_match"]["schema"]["enum"] == ["all", "any"]
    assert parameters["tags_match"]["schema"]["default"] == "all"
    assert parameters["title_only"]["schema"]["default"] is False
    for name in ("correspondent", "document_type"):
        bound = next(v for v in parameters[name]["schema"]["anyOf"] if "maxLength" in v)
        assert bound["maxLength"] == 256
    for name in ("created_after", "created_before"):
        formats = {v.get("format") for v in parameters[name]["schema"]["anyOf"]}
        assert "date" in formats


def test_reconcile_parameter_limits_are_pinned() -> None:
    parameters = _parameters(*RECONCILE)

    assert set(parameters) == {"after", "limit", "include_deleted"}
    assert parameters["limit"]["schema"]["minimum"] == 1
    assert parameters["limit"]["schema"]["maximum"] == 1000
    assert parameters["limit"]["schema"]["default"] == 500
    bound = next(v for v in parameters["after"]["schema"]["anyOf"] if "maxLength" in v)
    assert bound["maxLength"] == 128
    assert parameters["include_deleted"]["schema"]["default"] is True


def test_delete_path_parameter_limits_are_pinned() -> None:
    parameter = _parameters(*DELETE)["document_id"]

    assert parameter["in"] == "path" and parameter["required"] is True
    assert _constraints(parameter["schema"], "minLength", "maxLength") == {
        "minLength": 1,
        "maxLength": 128,
    }


# -- result schemas -----------------------------------------------------------


def test_search_result_schema_is_pinned() -> None:
    result = _schema("SearchResult")
    properties = set(result["properties"])

    assert set(result["required"]) == {"document_id", "title", "score", "snippet"}
    assert {
        "highlights",
        "title_html",
        "snippet_html",
        "matched_fields",
        "tags",
        "correspondent",
        "document_type",
        "created",
        "added",
        "modified",
        "owner_id",
    } <= properties
    assert set(_schema("SearchResponse")["required"]) == {
        "total",
        "limit",
        "offset",
        "results",
    }
    assert set(_schema("ReconcileResponse")["required"]) == {"items"}
    assert set(_schema("ProjectionItem")["required"]) == {
        "document_id",
        "updated_at",
        "deleted",
    }
