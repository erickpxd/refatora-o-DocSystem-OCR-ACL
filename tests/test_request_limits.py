"""Request size limits: body, query string, field lengths and query complexity."""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from search_service.config import DEFAULT_MAX_BODY_BYTES
from search_service.config import DEFAULT_MAX_QUERY_STRING_BYTES
from search_service.config import Settings
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app

AUTH = {"Authorization": "Bearer test-search-token"}
INDEX = "/api/v1/search/index"
BULK = "/api/v1/search/index/bulk"
EVENTS = "/api/v1/search/events"
QUERY = "/api/v1/search/query"
RECONCILE = "/api/v1/search/reconcile"


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("SEARCH_SERVICE_TOKEN", "test-search-token")
    for name in (
        "SEARCH_MAX_BODY_BYTES",
        "SEARCH_MAX_QUERY_STRING_BYTES",
        "SEARCH_BULK_MAX_BYTES",
        "SEARCH_BULK_MAX_ITEMS",
    ):
        monkeypatch.delenv(name, raising=False)
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    return TestClient(app)


def document(document_id: str = "doc-1", **fields) -> dict:
    return {"document_id": document_id, "title": "Titulo", "content": "texto", **fields}


def total(client: TestClient, q: str = "texto") -> int:
    response = client.get(QUERY, headers=AUTH, params={"q": q})
    assert response.status_code == 200, response.text
    return int(response.json()["total"])


# -- settings ---------------------------------------------------------------------


def test_limits_have_documented_defaults(monkeypatch) -> None:
    monkeypatch.delenv("SEARCH_MAX_BODY_BYTES", raising=False)
    monkeypatch.delenv("SEARCH_MAX_QUERY_STRING_BYTES", raising=False)

    settings = Settings.from_env()

    assert settings.max_body_bytes == DEFAULT_MAX_BODY_BYTES == 10 * 1024 * 1024
    assert settings.max_query_string_bytes == DEFAULT_MAX_QUERY_STRING_BYTES == 16384


def test_limits_come_from_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_MAX_BODY_BYTES", "2048")
    monkeypatch.setenv("SEARCH_MAX_QUERY_STRING_BYTES", "300")

    settings = Settings.from_env()

    assert (settings.max_body_bytes, settings.max_query_string_bytes) == (2048, 300)


@pytest.mark.parametrize(
    "name", ["SEARCH_MAX_BODY_BYTES", "SEARCH_MAX_QUERY_STRING_BYTES"]
)
@pytest.mark.parametrize("value", ["abc", "0", "-1", "1.5"])
def test_invalid_limits_fail_loudly(monkeypatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        Settings.from_env()


# -- body size ----------------------------------------------------------------------


@pytest.mark.parametrize("path", [INDEX, EVENTS])
def test_a_body_over_the_cap_is_413_and_nothing_is_stored(
    client: TestClient, monkeypatch, path: str
) -> None:
    monkeypatch.setenv("SEARCH_MAX_BODY_BYTES", "1000")
    body = json.dumps(document(content="x" * 2000)).encode()

    response = client.post(path, headers=AUTH, content=body)

    assert response.status_code == 413
    assert response.json()["code"] == "payload_too_large"
    assert "1000" in response.json()["message"]
    assert total(client, "x") == 0


def test_a_body_exactly_at_the_cap_is_accepted(client: TestClient, monkeypatch) -> None:
    body = json.dumps(document(content="y" * 100)).encode()
    monkeypatch.setenv("SEARCH_MAX_BODY_BYTES", str(len(body)))

    assert client.post(INDEX, headers=AUTH, content=body).status_code == 200

    monkeypatch.setenv("SEARCH_MAX_BODY_BYTES", str(len(body) - 1))
    assert client.post(INDEX, headers=AUTH, content=body).status_code == 413


def test_a_chunked_body_without_content_length_is_cut_off(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_MAX_BODY_BYTES", "1000")

    def chunks() -> Iterator[bytes]:
        yield b'{"document_id": "d", "title": "t", "content": "'
        for _ in range(100):
            yield b"z" * 100
        yield b'"}'

    response = client.post(INDEX, headers=AUTH, content=chunks())

    assert response.status_code == 413
    assert total(client, "z") == 0


def test_the_cap_applies_before_authentication(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_MAX_BODY_BYTES", "100")

    response = client.post(INDEX, content=b"x" * 101)  # no token at all

    assert response.status_code == 413


def test_the_default_cap_stops_an_oversized_body(client: TestClient) -> None:
    body = b"x" * (DEFAULT_MAX_BODY_BYTES + 1)

    response = client.post(INDEX, headers=AUTH, content=body)

    assert response.status_code == 413


def test_bulk_keeps_its_own_cap(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_MAX_BODY_BYTES", "100")
    batch = {"documents": [document(f"d{n}", content="c" * 200) for n in range(3)]}

    allowed = client.post(BULK, headers=AUTH, json=batch)
    monkeypatch.setenv("SEARCH_BULK_MAX_BYTES", "100")
    refused = client.post(BULK, headers=AUTH, json=batch)

    assert allowed.status_code == 200  # the general cap does not apply to bulk
    assert refused.status_code == 413
    assert refused.json()["code"] == "payload_too_large"


def test_bodiless_requests_are_not_affected(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_MAX_BODY_BYTES", "1")

    assert client.get(QUERY, headers=AUTH, params={"q": "x"}).status_code == 200
    assert client.get("/health").status_code == 200
    assert client.delete(f"{INDEX}/nope", headers=AUTH).status_code == 404


# -- query string --------------------------------------------------------------


def test_a_long_query_string_is_414_for_every_route(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_MAX_QUERY_STRING_BYTES", "200")
    padding = {"unknown": "u" * 300}

    for method, path in (
        ("get", QUERY),
        ("get", RECONCILE),
        ("post", INDEX),
        ("delete", f"{INDEX}/x"),
    ):
        response = client.request(method, path, headers=AUTH, params=padding)

        assert response.status_code == 414, (method, path)
        assert response.json()["code"] == "query_string_too_long"
        assert "200" in response.json()["message"]


def test_the_query_string_cap_applies_before_authentication(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_MAX_QUERY_STRING_BYTES", "50")

    assert client.get(QUERY, params={"q": "a" * 60}).status_code == 414


def test_a_query_string_at_the_cap_is_accepted(client: TestClient, monkeypatch) -> None:
    exact = "q=" + "a" * 98  # 100 bytes
    monkeypatch.setenv("SEARCH_MAX_QUERY_STRING_BYTES", "100")
    assert client.get(f"{QUERY}?{exact}", headers=AUTH).status_code == 200

    monkeypatch.setenv("SEARCH_MAX_QUERY_STRING_BYTES", "99")
    assert client.get(f"{QUERY}?{exact}", headers=AUTH).status_code == 414


def test_the_default_query_string_cap_rejects_a_huge_url(client: TestClient) -> None:
    long_tags = "&".join(f"tags=t{n}" for n in range(3000))  # ~ 20 KB

    response = client.get(f"{QUERY}?q=x&{long_tags}", headers=AUTH)

    assert response.status_code == 414


def test_a_maximal_legitimate_query_fits_the_default_cap(client: TestClient) -> None:
    params = {
        "q": "a" * 512,
        "tags": ["t" * 128] * 50,
        "correspondent": "c" * 256,
        "document_type": "d" * 256,
    }

    response = client.get(QUERY, headers=AUTH, params=params)

    assert response.status_code == 200


# -- field lengths -------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "limit"),
    [
        ("title", 512),
        ("content", 5_000_000),
        ("correspondent", 256),
        ("document_type", 256),
        ("document_id", 128),
    ],
)
def test_index_field_lengths_are_enforced_at_the_boundary(
    client: TestClient, field: str, limit: int
) -> None:
    def payload(length: int) -> dict:
        body = document("other")
        body[field] = "a" * length
        return body

    ok = client.post(INDEX, headers=AUTH, json=payload(limit))
    too_long = client.post(INDEX, headers=AUTH, json=payload(limit + 1))

    assert ok.status_code == 200, ok.text
    assert too_long.status_code == 422
    assert too_long.json()["detail"][0]["loc"][-1] == field
    assert too_long.json()["detail"][0]["type"] == "string_too_long"


def test_content_over_the_cap_is_422_and_not_stored(client: TestClient) -> None:
    response = client.post(INDEX, headers=AUTH, json=document(content="a" * 5_000_001))

    assert response.status_code == 422
    assert total(client, "texto") == 0


def test_tag_count_and_name_length_are_enforced(client: TestClient) -> None:
    assert (
        client.post(INDEX, headers=AUTH, json=document(tags=["t"] * 100)).status_code
        == 200
    )
    assert (
        client.post(
            INDEX, headers=AUTH, json=document("a", tags=["t"] * 101)
        ).status_code
        == 422
    )
    long_name = {"id": 1, "name": "n" * 129}
    assert (
        client.post(
            INDEX, headers=AUTH, json=document("b", tags=[long_name])
        ).status_code
        == 422
    )


# -- query complexity ----------------------------------------------------------


def test_q_length_is_bounded_at_512(client: TestClient) -> None:
    assert client.get(QUERY, headers=AUTH, params={"q": "a" * 512}).status_code == 200

    response = client.get(QUERY, headers=AUTH, params={"q": "a" * 513})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "q"]


@pytest.mark.parametrize("q", ["", "   "])
def test_an_empty_q_is_rejected_or_matches_nothing(client: TestClient, q: str) -> None:
    response = client.get(QUERY, headers=AUTH, params={"q": q})

    assert response.status_code in (200, 422)
    if response.status_code == 200:
        assert response.json()["total"] == 0


def test_the_number_of_distinct_terms_is_capped(client: TestClient) -> None:
    client.post(INDEX, headers=AUTH, json=document(content="term0 term1"))
    thirty_two = " ".join(f"term{n}" for n in range(32))
    thirty_three = " ".join(f"term{n}" for n in range(33))

    assert client.get(QUERY, headers=AUTH, params={"q": thirty_two}).status_code == 200
    response = client.get(QUERY, headers=AUTH, params={"q": thirty_three})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "q"]
    assert "32" in response.json()["detail"][0]["msg"]


def test_repeated_terms_count_once(client: TestClient) -> None:
    q = " ".join(["same"] * 200)[:512]

    assert client.get(QUERY, headers=AUTH, params={"q": q}).status_code == 200


@pytest.mark.parametrize(
    "q",
    [
        '"' * 512,
        "*" * 512,
        "(" * 256 + ")" * 256,
        "OR AND NOT NEAR " * 32,
        "a:b:c: " * 70,
        "^ - + " * 80,
        "\\" * 512,
        "\x00abc",
        "é" * 512,
        "😀" * 512,
    ],
)
def test_pathological_queries_are_answered_cleanly(client: TestClient, q: str) -> None:
    response = client.get(QUERY, headers=AUTH, params={"q": q})

    assert response.status_code in (200, 422), response.text
    assert response.status_code != 500


def test_the_tag_filter_is_bounded(client: TestClient) -> None:
    ok = client.get(QUERY, headers=AUTH, params={"q": "x", "tags": ["t"] * 50})
    many = client.get(QUERY, headers=AUTH, params={"q": "x", "tags": ["t"] * 51})
    long = client.get(QUERY, headers=AUTH, params={"q": "x", "tags": ["t" * 129]})

    assert ok.status_code == 200
    assert many.status_code == 422
    assert long.status_code == 422
