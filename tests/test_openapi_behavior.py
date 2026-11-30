"""The running app does what ``openapi.yaml`` says it does.

``test_openapi_contract.py`` proves the file matches the app's declarations;
this module proves the declarations are true, using the spec as the script:

* every constraint (min/max length, items, numeric range) is probed at the
  limit and just past it;
* every protected operation is called with a missing, a wrong and an
  unconfigured token;
* every status code the spec lists for an operation can be provoked, and every
  status the app returns is listed, so the spec neither promises nor hides.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from search_service import main as main_module
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app

SPEC: dict[str, Any] = yaml.safe_load(
    (Path(__file__).resolve().parent.parent / "openapi.yaml").read_text("utf-8")
)
TOKEN = "test-search-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}

INDEX = ("post", "/api/v1/search/index")
BULK = ("post", "/api/v1/search/index/bulk")
EVENTS = ("post", "/api/v1/search/events")
RECONCILE = ("get", "/api/v1/search/reconcile")
DELETE = ("delete", "/api/v1/search/index/{document_id}")
QUERY = ("get", "/api/v1/search/query")
HEALTH = ("get", "/health")
METRICS = ("get", "/metrics")

PROTECTED = [
    (method, path)
    for path, item in SPEC["paths"].items()
    for method, operation in item.items()
    if operation.get("security")
]


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("SEARCH_SERVICE_TOKEN", TOKEN)
    monkeypatch.delenv("SEARCH_BULK_MAX_ITEMS", raising=False)
    monkeypatch.delenv("SEARCH_BULK_MAX_BYTES", raising=False)
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    return TestClient(app)


def documented(method: str, path: str) -> set[str]:
    return set(SPEC["paths"][path][method]["responses"])


def call(
    client: TestClient,
    operation: tuple[str, str],
    *,
    headers: dict[str, str] | None = AUTH,
    path_params: dict[str, str] | None = None,
    **kwargs: Any,
):
    """Sends a request and checks the status it got is one the spec documents."""
    method, template = operation
    url = template.format(**(path_params or {}))
    response = client.request(method, url, headers=headers, **kwargs)
    assert str(response.status_code) in documented(method, template), (
        f"{method.upper()} {template} answered {response.status_code}, "
        f"which openapi.yaml does not document: {sorted(documented(method, template))}"
    )
    return response


def valid_document(document_id: str = "doc-1", **fields: Any) -> dict[str, Any]:
    return {
        "document_id": document_id,
        "title": "Titulo",
        "content": "conteudo",
        **fields,
    }


# -- authentication outcomes ---------------------------------------------------


def request_for(operation: tuple[str, str]) -> dict[str, Any]:
    """A request that is invalid on purpose: auth must be decided before it."""
    method, path = operation
    return {
        "path_params": {"document_id": "x"} if "{document_id}" in path else None,
        "json": {} if method == "post" else None,
    }


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_missing_token_is_401_before_any_validation(
    client: TestClient, method: str, path: str
) -> None:
    response = call(client, (method, path), headers=None, **request_for((method, path)))

    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["www-authenticate"] == 'Bearer realm="search-service"'
    assert response.json() == {
        "type": "urn:paperless-search:problem:token-missing",
        "title": "Authentication required",
        "status": 401,
        "detail": "Token ausente ou inválido.",
    }


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_wrong_token_is_401(client: TestClient, method: str, path: str) -> None:
    response = call(
        client,
        (method, path),
        headers={"Authorization": "Bearer not-the-token"},
        **request_for((method, path)),
    )

    assert response.status_code == 401


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_unconfigured_token_is_503_even_with_a_header(
    client: TestClient, monkeypatch, method: str, path: str
) -> None:
    monkeypatch.setenv("SEARCH_SERVICE_TOKEN", "")

    response = call(client, (method, path), **request_for((method, path)))

    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"
    assert "www-authenticate" not in response.headers
    body = response.json()
    assert body["status"] == 503
    assert body["type"] == "urn:paperless-search:problem:token-not-configured"


def test_health_needs_no_token(client: TestClient) -> None:
    response = call(client, HEALTH, headers=None)

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "search-service",
        "storage": "sqlite",
    }


def test_degraded_health_is_503_with_the_documented_body(
    client: TestClient, monkeypatch
) -> None:
    async def broken() -> bool:
        return False

    # /health keeps the repository object main.py imported at startup.
    monkeypatch.setattr(main_module.repo, "ping", broken)

    response = call(client, HEALTH, headers=None)

    assert response.status_code == 503
    assert response.json()["storage"] == "unavailable"


# -- limits probed straight from the spec --------------------------------------


def flatten(schema: dict[str, Any]) -> dict[str, Any]:
    """Merges a nullable ``anyOf`` into its one non-null variant."""
    if "anyOf" not in schema:
        return schema
    variants = [v for v in schema["anyOf"] if v.get("type") != "null"]
    return {**{k: v for k, v in schema.items() if k != "anyOf"}, **variants[0]}


def bound_cases(schema: dict[str, Any]) -> list[tuple[str, Any, bool]]:
    """(label, value, accepted) around every bound the schema declares."""
    schema = flatten(schema)
    cases: list[tuple[str, Any, bool]] = []
    if schema.get("type") == "integer":
        if "minimum" in schema:
            cases += [
                ("min", schema["minimum"], True),
                ("below-min", schema["minimum"] - 1, False),
            ]
        if "maximum" in schema:
            cases += [
                ("max", schema["maximum"], True),
                ("above-max", schema["maximum"] + 1, False),
            ]
    if schema.get("type") == "string":
        if schema.get("minLength", 0) >= 1:
            cases.append(("below-min-length", "a" * (schema["minLength"] - 1), False))
        if "maxLength" in schema:
            cases += [
                ("max-length", "a" * schema["maxLength"], True),
                ("above-max-length", "a" * (schema["maxLength"] + 1), False),
            ]
    if schema.get("type") == "array":
        if "maxItems" in schema:
            item = "a"
            cases += [
                ("max-items", [item] * schema["maxItems"], True),
                ("above-max-items", [item] * (schema["maxItems"] + 1), False),
            ]
        items = flatten(schema.get("items", {}))
        if "maxLength" in items:
            cases += [
                ("item-max-length", ["a" * items["maxLength"]], True),
                ("item-above-max-length", ["a" * (items["maxLength"] + 1)], False),
            ]
    return cases


def parameter_cases(operation: tuple[str, str], base: dict[str, Any]) -> list[Any]:
    """Bound cases for every query parameter the spec declares on ``operation``."""
    method, path = operation
    cases = []
    for parameter in SPEC["paths"][path][method].get("parameters", []):
        if parameter["in"] != "query":
            continue
        for label, value, accepted in bound_cases(parameter["schema"]):
            cases.append(
                pytest.param(
                    operation,
                    base,
                    parameter["name"],
                    value,
                    accepted,
                    id=f"{path.rsplit('/', 1)[-1]}-{parameter['name']}-{label}",
                )
            )
    return cases


@pytest.mark.parametrize(
    ("operation", "base", "name", "value", "accepted"),
    [
        *parameter_cases(QUERY, {"q": "documento"}),
        *parameter_cases(RECONCILE, {}),
    ],
)
def test_query_parameter_bounds_match_the_spec(
    client: TestClient,
    operation: tuple[str, str],
    base: dict[str, Any],
    name: str,
    value: Any,
    accepted: bool,
) -> None:
    response = call(client, operation, params={**base, name: value})

    assert (response.status_code == 422) is (not accepted), (name, response.text[:200])


def test_query_q_rejects_the_empty_string(client: TestClient) -> None:
    assert call(client, QUERY, params={"q": ""}).status_code == 422
    assert SPEC["paths"][QUERY[1]]["get"]["parameters"][0]["schema"]["minLength"] == 1


def test_delete_path_parameter_bounds_match_the_spec(client: TestClient) -> None:
    schema = next(p["schema"] for p in SPEC["paths"][DELETE[1]]["delete"]["parameters"])
    longest = "a" * schema["maxLength"]

    at_limit = call(client, DELETE, path_params={"document_id": longest})
    past_limit = call(client, DELETE, path_params={"document_id": longest + "a"})

    assert at_limit.status_code == 404  # accepted, just not indexed
    assert past_limit.status_code == 422


def body_cases() -> list[Any]:
    """Cases for every bounded property of the index payload (and tag name)."""
    schemas = SPEC["components"]["schemas"]
    cases = []
    for name, schema in schemas["IndexRequest"]["properties"].items():
        if name == "tags":
            tag_name = schemas["TagPayload"]["properties"]["name"]
            cases += [
                pytest.param(
                    "tags",
                    [{"name": value}],
                    accepted,
                    id=f"tags.name-{label}",
                )
                for label, value, accepted in bound_cases(tag_name)
            ]
        cases += [
            pytest.param(name, value, accepted, id=f"{name}-{label}")
            for label, value, accepted in bound_cases(schema)
        ]
    return cases


ENTRY_POINTS = ["index", "bulk-item", "event"]


def submit(client: TestClient, entry: str, document: dict[str, Any]):
    """Sends ``document`` through one of the three write paths.

    Returns (accepted, detail): the index and event endpoints answer 422 for a
    bad document, the bulk endpoint reports that one item as failed.
    """
    if entry == "index":
        response = call(client, INDEX, json=document)
        return response.status_code == 200, response.text
    if entry == "bulk-item":
        response = call(client, BULK, json={"documents": [document]})
        assert response.status_code == 200, response.text
        item = response.json()["results"][0]
        return item["status"] == "indexed", str(item["reason"])
    event = {
        "type": "document.created",
        "document_id": document.get("document_id", "doc-1"),
        "version": "2026-01-01T10:00:00Z",
        "document": document,
    }
    response = call(client, EVENTS, json=event)
    return response.status_code == 200, response.text


@pytest.mark.parametrize("entry", ENTRY_POINTS)
@pytest.mark.parametrize(("field", "value", "accepted"), body_cases())
def test_document_field_bounds_match_the_spec_on_every_write_path(
    client: TestClient, entry: str, field: str, value: Any, accepted: bool
) -> None:
    if entry == "event" and field == "modified" and accepted:
        pytest.skip("an event's document.modified must be an ISO instant == version")
    document = valid_document(**{field: value})

    ok, detail = submit(client, entry, document)

    assert ok is accepted, (entry, field, detail[:200])


def test_content_is_bounded(client: TestClient) -> None:
    limit = SPEC["components"]["schemas"]["IndexRequest"]["properties"]["content"][
        "maxLength"
    ]

    assert limit == 5_000_000
    assert submit(client, "index", valid_document(content="a" * limit))[0] is True
    assert (
        submit(client, "index", valid_document(content="a" * (limit + 1)))[0] is False
    )


@pytest.mark.parametrize("missing", ["document_id", "title", "content"])
def test_required_document_fields_are_enforced(
    client: TestClient, missing: str
) -> None:
    document = valid_document()
    del document[missing]

    assert submit(client, "index", document)[0] is False
    assert submit(client, "bulk-item", document)[0] is False


# -- batch caps ----------------------------------------------------------------


def batch(count: int) -> dict[str, Any]:
    return {"documents": [valid_document(f"doc-{n}") for n in range(count)]}


def test_default_batch_cap_is_the_one_the_spec_states(client: TestClient) -> None:
    documents = SPEC["components"]["schemas"]["BulkIndexRequest"]["properties"][
        "documents"
    ]
    cap = documents["x-max-items-default"]

    at_cap = call(client, BULK, json=batch(cap))
    over_cap = call(client, BULK, json=batch(cap + 1))

    assert at_cap.status_code == 200 and at_cap.json()["indexed"] == cap
    assert over_cap.status_code == 413
    assert over_cap.json()["code"] == "batch_too_large"


def test_batch_cap_follows_the_environment_variable_named_in_the_spec(
    client: TestClient, monkeypatch
) -> None:
    documents = SPEC["components"]["schemas"]["BulkIndexRequest"]["properties"][
        "documents"
    ]
    monkeypatch.setenv(documents["x-max-items-env"], "3")

    assert call(client, BULK, json=batch(3)).status_code == 200
    assert call(client, BULK, json=batch(4)).status_code == 413


def test_empty_batch_is_rejected_as_the_spec_says(client: TestClient) -> None:
    schema = SPEC["components"]["schemas"]["BulkIndexRequest"]["properties"][
        "documents"
    ]

    assert schema["minItems"] == 1
    assert call(client, BULK, json={"documents": []}).status_code == 422


def test_default_byte_cap_is_the_one_the_description_states(
    client: TestClient,
) -> None:
    description = SPEC["paths"][BULK[1]]["post"]["description"]
    assert "10485760 bytes" in description

    response = call(client, BULK, content=b"x" * (10_485_760 + 1))

    assert response.status_code == 413
    assert response.json()["code"] == "payload_too_large"


# -- every documented status is real, and 422 has one shape --------------------


def trigger_422(operation: tuple[str, str]) -> Callable[..., Any]:
    return lambda client, **_: call(client, operation, **request_for(operation))


def indexed_then_delete(client: TestClient, **_: Any):
    call(client, INDEX, json=valid_document("gone"))
    return call(client, DELETE, path_params={"document_id": "gone"})


def auth(mode: str, operation: tuple[str, str]) -> Callable[..., Any]:
    def run(client: TestClient, monkeypatch, **_: Any):
        headers: dict[str, str] | None = None if mode == "401" else AUTH
        if mode == "503":
            monkeypatch.setenv("SEARCH_SERVICE_TOKEN", "")
        return call(client, operation, headers=headers, **request_for(operation))

    return run


def wrong_scope(operation: tuple[str, str]) -> Callable[..., Any]:
    """A valid token that only holds the other scope."""
    wanted = SPEC["paths"][operation[1]][operation[0]]["security"][0]["bearerAuth"][0]

    def run(client: TestClient, monkeypatch, **_: Any):
        monkeypatch.setenv("SEARCH_SERVICE_TOKEN", "")
        monkeypatch.setenv("SEARCH_SERVICE_READ_TOKEN", "read-secret")
        monkeypatch.setenv("SEARCH_SERVICE_WRITE_TOKEN", "write-secret")
        other = "read-secret" if wanted == "search:write" else "write-secret"
        return call(
            client,
            operation,
            headers={"Authorization": f"Bearer {other}"},
            **request_for(operation),
        )

    return run


def too_long_query_string(operation: tuple[str, str]) -> Callable[..., Any]:
    def run(client: TestClient, monkeypatch, **_: Any):
        monkeypatch.setenv("SEARCH_MAX_QUERY_STRING_BYTES", "64")
        path_params = request_for(operation)["path_params"]
        return call(client, operation, path_params=path_params, params={"q": "a" * 65})

    return run


def body_over_the_cap(operation: tuple[str, str]) -> Callable[..., Any]:
    def run(client: TestClient, monkeypatch, **_: Any):
        monkeypatch.setenv("SEARCH_MAX_BODY_BYTES", "64")
        return call(client, operation, content=b"x" * 65)

    return run


def rate_limited(operation: tuple[str, str]) -> Callable[..., Any]:
    def run(client: TestClient, monkeypatch, **_: Any):
        monkeypatch.setenv("SEARCH_RATE_LIMIT_TOKEN_REQUESTS", "1")
        call(client, operation, **request_for(operation))  # spends the budget
        return call(client, operation, **request_for(operation))

    return run


def small_cap(client: TestClient, monkeypatch, **_: Any):
    monkeypatch.setenv("SEARCH_BULK_MAX_ITEMS", "1")
    return call(client, BULK, json=batch(2))


def metrics_disabled(client: TestClient, monkeypatch, **_: Any):
    monkeypatch.setenv("SEARCH_METRICS_ENABLED", "false")
    return call(client, METRICS, headers=None)


def degraded(client: TestClient, monkeypatch, **_: Any):
    async def broken() -> bool:
        return False

    monkeypatch.setattr(main_module.repo, "ping", broken)
    return call(client, HEALTH, headers=None)


TRIGGERS: dict[tuple[str, str, str], Callable[..., Any]] = {
    (*HEALTH, "200"): lambda client, **_: call(client, HEALTH, headers=None),
    (*HEALTH, "503"): degraded,
    (*METRICS, "200"): lambda client, **_: call(client, METRICS, headers=None),
    (*METRICS, "404"): metrics_disabled,
    (*INDEX, "200"): lambda client, **_: call(client, INDEX, json=valid_document()),
    (*INDEX, "422"): lambda client, **_: call(client, INDEX, json={}),
    (*BULK, "200"): lambda client, **_: call(client, BULK, json=batch(1)),
    (*BULK, "413"): small_cap,
    (*BULK, "422"): lambda client, **_: call(client, BULK, json={"documents": []}),
    (*EVENTS, "200"): lambda client, **_: call(
        client,
        EVENTS,
        json={
            "type": "document.deleted",
            "document_id": "x",
            "version": "2026-01-01T10:00:00Z",
        },
    ),
    (*EVENTS, "422"): lambda client, **_: call(client, EVENTS, json={}),
    (*RECONCILE, "200"): lambda client, **_: call(client, RECONCILE),
    (*RECONCILE, "422"): lambda client, **_: call(
        client, RECONCILE, params={"limit": 0}
    ),
    (*DELETE, "204"): indexed_then_delete,
    (*DELETE, "404"): lambda client, **_: call(
        client, DELETE, path_params={"document_id": "never-indexed"}
    ),
    (*DELETE, "422"): lambda client, **_: call(
        client, DELETE, path_params={"document_id": "a" * 129}
    ),
    (*QUERY, "200"): lambda client, **_: call(client, QUERY, params={"q": "x"}),
    (*QUERY, "422"): lambda client, **_: call(client, QUERY, params={"limit": 5}),
}
for _operation in PROTECTED:
    TRIGGERS[(*_operation, "401")] = auth("401", _operation)
    TRIGGERS[(*_operation, "403")] = wrong_scope(_operation)
    TRIGGERS[(*_operation, "503")] = auth("503", _operation)
    TRIGGERS[(*_operation, "429")] = rate_limited(_operation)
    TRIGGERS[(*_operation, "414")] = too_long_query_string(_operation)
TRIGGERS[(*INDEX, "413")] = body_over_the_cap(INDEX)
TRIGGERS[(*EVENTS, "413")] = body_over_the_cap(EVENTS)

DOCUMENTED = [
    (method, path, status)
    for path, item in SPEC["paths"].items()
    for method, operation in item.items()
    for status in operation["responses"]
]


@pytest.mark.parametrize(("method", "path", "status"), DOCUMENTED)
def test_every_documented_status_can_be_provoked(
    client: TestClient, monkeypatch, method: str, path: str, status: str
) -> None:
    trigger = TRIGGERS.get((method, path, status))
    assert trigger is not None, (
        f"{method.upper()} {path} documents {status} but no test provokes it"
    )

    response = trigger(client, monkeypatch=monkeypatch)

    assert str(response.status_code) == status


def test_every_trigger_belongs_to_a_documented_status() -> None:
    assert set(TRIGGERS) <= set(DOCUMENTED)


def test_validation_errors_have_the_documented_shape(client: TestClient) -> None:
    schema = SPEC["components"]["schemas"]
    assert set(schema["HTTPValidationError"]["properties"]) == {"detail"}

    response = call(client, INDEX, json={"document_id": "", "title": "t"})

    assert response.status_code == 422
    errors = response.json()["detail"]
    assert {error["loc"][-1] for error in errors} == {"document_id", "content"}
    assert all({"loc", "msg", "type"} <= set(error) for error in errors)
