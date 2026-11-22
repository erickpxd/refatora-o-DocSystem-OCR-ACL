import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from bff.app import create_app
from bff.security import READ, SEARCH, WRITE

TASK_ID = str(uuid4())
UPLOAD = {"document": ("test.pdf", b"%PDF-synthetic", "application/pdf")}
ID_KEY = "demo-upload-key-0001"


@pytest.fixture(scope="module")
def signing():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return key, {**jwk, "kid": "test"}


@pytest.fixture
def make_client(signing, monkeypatch, tmp_path):
    key, jwk = signing
    monkeypatch.setenv("BFF_SEARCH_TOKEN", "read-secret")
    config = {
        "issuer": "https://issuer.example.com",
        "audience": "test-bff",
        "jwks": {"keys": [jwk]},
        "paperless_tokens": {"alice": "alice-token", "bob": "bob-token"},
    }

    def headers(scope, **overrides):
        claims = {
            "iss": config["issuer"],
            "aud": config["audience"],
            "sub": "alice",
            "exp": int(time.time()) + 60,
            "scope": scope,
            **overrides,
        }
        encoded = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test"})
        return {
            "Authorization": f"Bearer {encoded}",
            "X-Request-ID": "course-regression",
        }

    def client(handler):
        return TestClient(
            create_app(
                config=config,
                receipt_path=tmp_path / "receipts.db",
                transport=httpx.MockTransport(handler),
            )
        )

    return client, headers


def test_search_hydrates_only_authorized_documents_and_preserves_ranking(make_client):
    client, headers = make_client
    trace_id = "a" * 32

    def upstream(request):
        assert request.headers["x-request-id"] == "course-regression"
        assert request.headers["traceparent"].split("-")[1] == trace_id
        if request.url.host == "search-service":
            assert request.headers["authorization"] == "Bearer read-secret"
            return httpx.Response(
                200,
                json={
                    "total": 3,
                    "results": [{"document_id": i} for i in ("3", "2", "1")],
                },
            )
        assert request.headers["authorization"] == "Token alice-token"
        assert request.url.params["id__in"] == "3,2,1"
        return httpx.Response(
            200, json={"results": [{"id": 1, "title": "A"}, {"id": 3, "title": "C"}]}
        )

    with client(upstream) as api:
        response = api.get(
            "/bff/search?q=invoice",
            headers={
                **headers(SEARCH),
                "traceparent": f"00-{trace_id}-{'b' * 16}-01",
            },
        )
        assert response.status_code == 200
        assert response.headers["X-Request-ID"] == "course-regression"
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json() == {
            "items": [{"id": 3, "title": "C"}, {"id": 1, "title": "A"}],
            "source": "search",
            "degraded": False,
        }


def test_search_retries_then_falls_back_with_metrics_and_safe_logs(
    make_client, caplog, monkeypatch
):
    monkeypatch.setattr(logging.getLogger("bff"), "propagate", True)
    client, headers = make_client
    calls = []

    def upstream(request):
        calls.append(request)
        if request.url.host == "search-service":
            return httpx.Response(503, json={"detail": "private upstream error"})
        assert request.headers["x-paperless-search-mode"] == "legacy"
        return httpx.Response(200, json={"results": [{"id": 1, "title": "Legacy"}]})

    with client(upstream) as api:
        result = api.get(
            "/bff/search?q=private-document-query", headers=headers(SEARCH)
        )
        assert result.json() == {
            "items": [{"id": 1, "title": "Legacy"}],
            "source": "legacy",
            "degraded": True,
        }
        assert [r.url.host for r in calls] == [
            "search-service",
            "search-service",
            "webserver",
        ]
        assert calls[0].headers["traceparent"] != calls[1].headers["traceparent"]
        metrics = api.get("/metrics").text
        assert 'bff_search_fallback_total{reason="search_unavailable"} 1.0' in metrics
        error_labels = 'operation="query",outcome="http_5xx",upstream="search"'
        assert f"bff_upstream_errors_total{{{error_labels}}} 2.0" in metrics
        assert "bff_upstream_duration_seconds_bucket" in metrics
    events = [
        json.loads(event.message) for event in caplog.records if event.name == "bff"
    ]
    assert any(
        event["event"] == "search_fallback"
        and event["request_id"] == "course-regression"
        for event in events
    )
    assert all(
        term not in caplog.text
        for term in (
            "private-document-query",
            "read-secret",
            "alice-token",
            "private upstream error",
        )
    )


@pytest.mark.parametrize(
    "mode, status, source",
    [
        ("bad_json", 200, "legacy"),
        ("empty", 200, "search"),
        ("forbidden", 502, None),
    ],
)
def test_search_distinguishes_invalid_empty_and_credential_failures(
    make_client, mode, status, source
):
    client, headers = make_client

    def upstream(request):
        if request.url.host == "search-service":
            if mode == "bad_json":
                return httpx.Response(200, text="invalid")
            if mode == "forbidden":
                return httpx.Response(403)
        return httpx.Response(200, json={"results": []})

    with client(upstream) as api:
        response = api.get("/bff/search?q=invoice", headers=headers(SEARCH))
        assert response.status_code == status
        assert response.json().get("source") == source


def test_requires_valid_issuer_audience_expiration_identity_and_scope(make_client):
    client, headers = make_client
    with client(lambda _: pytest.fail("Unauthorized call reached upstream")) as api:
        for auth, status in [
            ({}, 401),
            (headers(READ, exp=0), 401),
            (headers(READ, aud="another-audience"), 401),
            (headers(READ, iss="https://untrusted.example.com"), 401),
            (headers(READ, sub="unmapped"), 403),
            (headers(WRITE), 403),
        ]:
            result = api.get("/bff/documents/1", headers=auth)
            assert result.status_code == status
            assert result.json()["request_id"] == result.headers["X-Request-ID"]


def test_details_omit_content_and_hide_inaccessible_documents(make_client):
    client, headers = make_client

    def upstream(request):
        if request.url.path.endswith("/1/"):
            return httpx.Response(
                200, json={"id": 1, "title": "Example", "content": "private text"}
            )
        return httpx.Response(403)

    with client(upstream) as api:
        result = api.get("/bff/documents/1", headers=headers(READ))
        assert result.json() == {"id": 1, "title": "Example", "text_available": True}
        assert api.get("/bff/documents/2", headers=headers(READ)).status_code == 404


def test_upload_receipts_are_durable_and_conflicting_content_is_rejected(make_client):
    client, headers = make_client
    calls = []

    def upstream(request):
        calls.append(request)
        assert request.url.path == "/api/documents/post_document/"
        assert request.headers["authorization"] == "Token alice-token"
        assert b"%PDF-synthetic" in request.content
        return httpx.Response(200, json=TASK_ID)

    auth = {**headers(WRITE), "Idempotency-Key": ID_KEY}
    with client(upstream) as api:
        result = api.post("/bff/upload", headers=auth, files=UPLOAD)
        assert result.status_code == 202
        assert result.json() == {"task_id": TASK_ID, "status": "queued"}
    with client(upstream) as api:
        assert (
            api.post("/bff/upload", headers=auth, files=UPLOAD).json() == result.json()
        )
        other = {"document": ("test.pdf", b"%PDF-different", "application/pdf")}
        assert api.post("/bff/upload", headers=auth, files=other).status_code == 409
    assert len(calls) == 1


def test_concurrent_replays_only_submit_one_upload(make_client):
    client, headers = make_client
    entered = Event()
    release = Event()

    async def upstream(_request):
        import asyncio

        entered.set()
        assert await asyncio.to_thread(release.wait, 5)
        return httpx.Response(200, json=TASK_ID)

    auth = {**headers(WRITE), "Idempotency-Key": ID_KEY}
    with client(upstream) as api, ThreadPoolExecutor() as pool:
        first = pool.submit(api.post, "/bff/upload", headers=auth, files=UPLOAD)
        try:
            assert entered.wait(5)
            assert (
                api.post("/bff/upload", headers=auth, files=UPLOAD).status_code == 409
            )
        finally:
            release.set()
        assert first.result(timeout=5).status_code == 202


def test_ambiguous_post_is_never_retried(make_client):
    client, headers = make_client
    calls = []

    def upstream(request):
        calls.append(request)
        raise httpx.ReadTimeout("uncertain acceptance")

    auth = {**headers(WRITE), "Idempotency-Key": ID_KEY}
    with client(upstream) as api:
        assert api.post("/bff/upload", headers=auth, files=UPLOAD).status_code == 503
        assert api.post("/bff/upload", headers=auth, files=UPLOAD).status_code == 409
    assert len(calls) == 1


@pytest.mark.parametrize(
    "paperless, search, ocr, status, degraded",
    [
        (200, 200, 200, 200, False),
        (200, 503, 200, 200, True),
        (200, 200, 503, 200, True),
        (503, 200, 200, 503, None),
    ],
)
def test_health_and_readiness(make_client, paperless, search, ocr, status, degraded):
    client, _ = make_client
    upstreams = {"webserver": paperless, "search-service": search, "ocr-service": ocr}
    with client(lambda request: httpx.Response(upstreams[request.url.host])) as api:
        assert api.get("/healthz").json() == {"status": "ok"}
        result = api.get("/readyz")
        assert result.status_code == status
        assert result.json().get("degraded") == degraded


def test_rejects_mime_mismatch_before_forwarding(make_client):
    client, headers = make_client
    with client(lambda _: pytest.fail("Invalid upload reached Paperless")) as api:
        invalid = {"document": ("test.pdf", b"invalid", "application/pdf")}
        auth = {**headers(WRITE), "Idempotency-Key": ID_KEY}
        assert api.post("/bff/upload", headers=auth, files=invalid).status_code == 415


def test_openapi_contract_resolves_live_paths_and_schemas(make_client):
    from jsonschema import Draft202012Validator
    from openapi_spec_validator import validate
    from referencing import Registry, Resource
    from referencing.jsonschema import DRAFT202012
    from yaml import safe_load

    client, headers = make_client

    def upstream(request):
        if request.url.host == "search-service":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, json={"id": 1, "title": "Example", "content": ""})

    with client(upstream) as api:
        definition = safe_load(api.get("/openapi.yaml").text)
        validate(definition)
        contract_uri = "https://fixtures.example.com/openapi.yaml"
        registry = Registry().with_resource(
            contract_uri,
            Resource.from_contents(definition, default_specification=DRAFT202012),
        )
        for path, url, scope, status in [
            ("/healthz", "/healthz", "", 200),
            ("/bff/search", "/bff/search?q=example", SEARCH, 200),
            ("/bff/documents/{id}", "/bff/documents/1", READ, 200),
            ("/bff/documents/{id}", "/bff/documents/1", WRITE, 403),
        ]:
            response = api.get(url, headers=headers(scope) if scope else {})
            assert response.status_code == status
            definition_at = definition["paths"][path]["get"]["responses"][str(status)]
            if "$ref" in definition_at:
                definition_at = definition["components"]["responses"][
                    definition_at["$ref"].rsplit("/", 1)[1]
                ]
            schema = definition_at["content"]["application/json"]["schema"]
            if "$ref" in schema:
                schema = {"$ref": contract_uri + schema["$ref"]}
            Draft202012Validator(schema, registry=registry).validate(response.json())
