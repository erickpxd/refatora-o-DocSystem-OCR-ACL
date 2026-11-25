"""The audit log: what is recorded, what is never recorded, and when."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from search_service import audit
from search_service.config import DEFAULT_AUDIT_MAX_DOCUMENT_IDS
from search_service.config import Settings
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app

WRITE = "write-secret-0123456789"
READ = "read-secret-0123456789"
SECRET_TITLE = "TITULO-CONFIDENCIAL-9"
SECRET_CONTENT = "CONTEUDO-CONFIDENCIAL-9"
SECRET_QUERY = "consulta-confidencial-9"

INDEX = "/api/v1/search/index"
BULK = "/api/v1/search/index/bulk"
EVENTS = "/api/v1/search/events"
QUERY = "/api/v1/search/query"
RECONCILE = "/api/v1/search/reconcile"


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:12]


def doc(document_id: str = "doc-1", **fields: Any) -> dict[str, Any]:
    return {
        "document_id": document_id,
        "title": SECRET_TITLE,
        "content": SECRET_CONTENT,
        **fields,
    }


@pytest.fixture
def client(tmp_path, monkeypatch, caplog) -> TestClient:
    for name in (
        "SEARCH_SERVICE_TOKEN",
        "SEARCH_AUDIT_ENABLED",
        "SEARCH_AUDIT_READ_SAMPLE_RATE",
        "SEARCH_AUDIT_MAX_DOCUMENT_IDS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SEARCH_SERVICE_READ_TOKEN", READ)
    monkeypatch.setenv("SEARCH_SERVICE_WRITE_TOKEN", WRITE)
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    caplog.set_level(logging.DEBUG, logger="search_service.audit")
    return TestClient(app)


def events(caplog) -> list[dict[str, Any]]:
    return [
        record.fields  # type: ignore[attr-defined]
        for record in caplog.records
        if record.name == "search_service.audit"
    ]


def only(caplog) -> dict[str, Any]:
    found = events(caplog)
    assert len(found) == 1, found
    return found[0]


def raw_log(caplog) -> str:
    return "\n".join(json.dumps(event) for event in events(caplog))


# -- mutations -----------------------------------------------------------------


def test_index_success_is_attributable(client: TestClient, caplog) -> None:
    response = client.post(INDEX, headers=bearer(WRITE), json=doc("doc-7"))

    event = only(caplog)
    assert response.status_code == 200
    assert event["event"] == "audit"
    assert event["category"] == "mutation"
    assert event["action"] == "index"
    assert event["outcome"] == "success"
    assert event["status"] == 200
    assert event["document_ids"] == ["doc-7"]
    assert event["document_count"] == 1
    assert event["document_ids_truncated"] is False
    assert event["token_fp"] == fingerprint(WRITE)
    assert event["authenticated"] is True
    assert event["request_id"] == response.headers["x-request-id"]
    assert isinstance(event["latency_ms"], float) and event["latency_ms"] >= 0
    assert event["client_ip"]
    stamp = datetime.fromisoformat(event["ts"])
    assert stamp.utcoffset().total_seconds() == 0  # type: ignore[union-attr]


def test_bulk_records_the_ids_and_the_per_item_outcome(
    client: TestClient, caplog
) -> None:
    batch = {"documents": [doc("a"), doc("b"), {"document_id": "c", "title": ""}]}

    response = client.post(BULK, headers=bearer(WRITE), json=batch)

    event = only(caplog)
    assert response.status_code == 200
    assert event["action"] == "bulk_index"
    assert event["outcome"] == "success"
    assert event["document_ids"] == ["a", "b", "c"]
    assert event["document_count"] == 3
    assert event["detail"] == {"indexed": 2, "failed": 1}


def test_bulk_too_large_is_recorded_as_rejected(
    client: TestClient, caplog, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_BULK_MAX_ITEMS", "1")

    client.post(BULK, headers=bearer(WRITE), json={"documents": [doc("a"), doc("b")]})

    event = only(caplog)
    assert (event["status"], event["outcome"]) == (413, "rejected")
    assert event["document_ids"] == []


def test_delete_records_the_id_and_the_outcome(client: TestClient, caplog) -> None:
    client.post(INDEX, headers=bearer(WRITE), json=doc("gone"))
    caplog.clear()

    ok = client.delete(f"{INDEX}/gone", headers=bearer(WRITE))
    missing = client.delete(f"{INDEX}/gone", headers=bearer(WRITE))

    first, second = events(caplog)
    assert (ok.status_code, missing.status_code) == (204, 404)
    assert (first["action"], first["outcome"]) == ("delete", "success")
    assert (second["action"], second["outcome"]) == ("delete", "not_found")
    assert first["document_ids"] == second["document_ids"] == ["gone"]
    assert first["token_fp"] == fingerprint(WRITE)


def test_change_event_records_type_and_whether_it_applied(
    client: TestClient, caplog
) -> None:
    body = {
        "type": "document.deleted",
        "document_id": "d9",
        "version": "2026-01-01T10:00:00Z",
        "event_id": "evt-1",
    }

    client.post(EVENTS, headers=bearer(WRITE), json=body)

    event = only(caplog)
    assert event["action"] == "change_event"
    assert event["document_ids"] == ["d9"]
    assert event["detail"] == {
        "event_type": "document.deleted",
        "event_id": "evt-1",
        "applied": True,
    }


def test_validation_failures_are_recorded_without_the_payload(
    client: TestClient, caplog
) -> None:
    client.post(INDEX, headers=bearer(WRITE), json={"title": SECRET_TITLE})

    event = only(caplog)
    assert (event["status"], event["outcome"]) == (422, "rejected")
    assert event["authenticated"] is True
    assert SECRET_TITLE not in raw_log(caplog)


# -- auth failures -------------------------------------------------------------


def test_a_missing_token_is_an_auth_event_without_a_fingerprint(
    client: TestClient, caplog
) -> None:
    client.post(INDEX, json=doc())

    event = only(caplog)
    assert event["category"] == "auth"
    assert event["action"] == "index"
    assert (event["status"], event["outcome"]) == (401, "auth_failed")
    assert event["token_fp"] is None
    assert event["authenticated"] is False


def test_a_wrong_token_is_fingerprinted_but_never_logged(
    client: TestClient, caplog
) -> None:
    guess = "attacker-guess-0123456789"

    client.post(INDEX, headers=bearer(guess), json=doc())

    event = only(caplog)
    assert (event["status"], event["outcome"]) == (401, "auth_failed")
    assert event["token_fp"] == fingerprint(guess)
    assert guess not in raw_log(caplog)


def test_a_wrong_scope_is_an_auth_event_that_still_names_the_document(
    client: TestClient, caplog
) -> None:
    response = client.delete(f"{INDEX}/victim", headers=bearer(READ))

    event = only(caplog)
    assert response.status_code == 403
    assert (event["category"], event["outcome"]) == ("auth", "auth_failed")
    assert event["action"] == "delete"
    assert event["document_ids"] == ["victim"]
    assert event["token_fp"] == fingerprint(READ)
    assert event["authenticated"] is False


def test_a_misconfigured_service_is_recorded_as_unavailable(
    client: TestClient, caplog, monkeypatch
) -> None:
    monkeypatch.delenv("SEARCH_SERVICE_WRITE_TOKEN")

    client.post(INDEX, headers=bearer(WRITE), json=doc())

    event = only(caplog)
    assert (event["status"], event["outcome"]) == (503, "unavailable")


def test_rate_limited_requests_are_recorded(
    client: TestClient, caplog, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_RATE_LIMIT_IP_REQUESTS", "1")
    client.get(QUERY, headers=bearer(READ), params={"q": "x"})
    caplog.clear()

    client.post(INDEX, headers=bearer(WRITE), json=doc())

    event = only(caplog)
    assert (event["status"], event["outcome"]) == (429, "rate_limited")
    assert event["action"] == "index"


def test_size_limit_refusals_are_recorded(
    client: TestClient, caplog, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_MAX_BODY_BYTES", "50")
    monkeypatch.setenv("SEARCH_MAX_QUERY_STRING_BYTES", "40")

    client.post(INDEX, headers=bearer(WRITE), content=b"x" * 60)
    client.get(QUERY, headers=bearer(READ), params={"q": "a" * 60})

    body_event, query_event = events(caplog)
    assert (body_event["status"], body_event["outcome"]) == (413, "rejected")
    assert (query_event["status"], query_event["outcome"]) == (414, "rejected")


def test_refusals_are_logged_as_warnings_and_successes_as_info(
    client: TestClient, caplog
) -> None:
    client.post(INDEX, headers=bearer(WRITE), json=doc())
    client.post(INDEX, json=doc())

    levels = [r.levelno for r in caplog.records if r.name == "search_service.audit"]
    assert levels == [logging.INFO, logging.WARNING]


# -- redaction -----------------------------------------------------------------


def test_no_secret_and_no_document_content_ever_reaches_the_log(
    client: TestClient, caplog, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_AUDIT_READ_SAMPLE_RATE", "1")
    guess = "attacker-guess-0123456789"
    invalid = {"document_id": "c", "title": SECRET_TITLE, "content": 5}

    client.post(INDEX, headers=bearer(WRITE), json=doc("a"))
    client.post(BULK, headers=bearer(WRITE), json={"documents": [doc("b"), invalid]})
    client.post(
        EVENTS,
        headers=bearer(WRITE),
        json={
            "type": "document.updated",
            "document_id": "e",
            "version": "2026-01-01T10:00:00Z",
            "document": doc("e"),
        },
    )
    client.get(QUERY, headers=bearer(READ), params={"q": SECRET_QUERY})
    client.get(RECONCILE, headers=bearer(WRITE))
    client.delete(f"{INDEX}/a", headers=bearer(WRITE))
    client.post(INDEX, headers=bearer(guess), json=doc("z"))
    client.post(INDEX, headers=bearer(READ), json=doc("z"))
    client.post(INDEX, headers=bearer(WRITE), json={"title": SECRET_TITLE})

    text = raw_log(caplog)
    assert len(events(caplog)) == 9
    for forbidden in (
        WRITE,
        READ,
        guess,
        SECRET_TITLE,
        SECRET_CONTENT,
        SECRET_QUERY,
        "Bearer",
    ):
        assert forbidden not in text, forbidden


def test_the_fingerprint_is_short_and_not_the_secret() -> None:
    fp = audit.token_fingerprint(f"Bearer {WRITE}")

    assert fp == fingerprint(WRITE)
    assert fp is not None and len(fp) == 12
    assert WRITE not in fp
    assert audit.token_fingerprint("bearer " + WRITE) == fp
    assert audit.token_fingerprint(None) is None
    assert audit.token_fingerprint("Basic abc") is None
    assert audit.token_fingerprint("Bearer ") is None


def test_document_ids_are_truncated_and_cannot_forge_log_lines(
    client: TestClient, caplog
) -> None:
    nasty = "id\n" + '{"event":"forged"}' + "x" * 300

    client.delete(f"{INDEX}/x", headers=bearer(READ))
    client.post(
        BULK, headers=bearer(WRITE), json={"documents": [{"document_id": nasty}]}
    )

    lines = raw_log(caplog).splitlines()
    assert len(lines) == 2  # still one line per event
    event = json.loads(lines[1])
    assert all(len(item) <= 128 for item in event["document_ids"])


def test_the_number_of_listed_ids_is_capped(
    client: TestClient, caplog, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_AUDIT_MAX_DOCUMENT_IDS", "3")
    documents = [doc(f"d{n}") for n in range(10)]

    client.post(BULK, headers=bearer(WRITE), json={"documents": documents})

    event = only(caplog)
    assert event["document_ids"] == ["d0", "d1", "d2"]
    assert event["document_count"] == 10
    assert event["document_ids_truncated"] is True


# -- request ids ---------------------------------------------------------------


def test_every_response_has_a_unique_request_id(client: TestClient) -> None:
    ids = {client.get("/health").headers["x-request-id"] for _ in range(5)}

    assert len(ids) == 5


def test_a_well_formed_caller_request_id_is_kept(client: TestClient, caplog) -> None:
    headers = {**bearer(WRITE), "X-Request-ID": "monolith-req_42.a:b"}

    response = client.post(INDEX, headers=headers, json=doc())

    assert response.headers["x-request-id"] == "monolith-req_42.a:b"
    assert only(caplog)["request_id"] == "monolith-req_42.a:b"


@pytest.mark.parametrize(
    "supplied", [b"has space", b"x" * 65, b"a;b", "é".encode("latin-1"), b""]
)
def test_a_malformed_request_id_is_replaced(client: TestClient, supplied) -> None:
    response = client.get("/health", headers={"X-Request-ID": supplied})

    assert response.headers["x-request-id"].encode() != supplied
    assert len(response.headers["x-request-id"]) == 32


# -- reads ---------------------------------------------------------------------


def test_successful_reads_are_not_logged_by_default(client: TestClient, caplog) -> None:
    client.get(QUERY, headers=bearer(READ), params={"q": "x"})
    client.get(RECONCILE, headers=bearer(WRITE))

    assert events(caplog) == []


def test_failed_reads_are_always_logged(client: TestClient, caplog) -> None:
    client.get(QUERY, params={"q": "x"})
    client.get(QUERY, headers=bearer(READ), params={"q": ""})

    first, second = events(caplog)
    assert (first["category"], first["outcome"]) == ("auth", "auth_failed")
    assert (second["category"], second["outcome"]) == ("read", "rejected")


def test_sampled_reads_are_a_request_level_summary_without_the_query_text(
    client: TestClient, caplog, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_AUDIT_READ_SAMPLE_RATE", "1")
    client.post(INDEX, headers=bearer(WRITE), json=doc("hit", content="alfa beta"))
    caplog.clear()

    client.get(QUERY, headers=bearer(READ), params={"q": "alfa beta", "limit": 5})

    event = only(caplog)
    assert (event["category"], event["action"]) == ("read", "query")
    assert event["token_fp"] == fingerprint(READ)
    assert event["detail"] == {
        "q_chars": 9,
        "terms": 2,
        "limit": 5,
        "offset": 0,
        "returned": 1,
        "total": 1,
    }
    assert "alfa" not in raw_log(caplog)


def test_reconcile_summary_when_sampled(
    client: TestClient, caplog, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_AUDIT_READ_SAMPLE_RATE", "1")

    client.get(RECONCILE, headers=bearer(WRITE), params={"limit": 10})

    event = only(caplog)
    assert event["action"] == "reconcile"
    assert event["detail"] == {"returned": 0, "limit": 10, "paged": False}


def test_the_sample_rate_decides_which_reads_are_logged(
    client: TestClient, caplog, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_AUDIT_READ_SAMPLE_RATE", "0.25")
    draws = iter([0.10, 0.24, 0.25, 0.90])
    monkeypatch.setattr(audit, "sampler", lambda: next(draws))

    for _ in range(4):
        client.get(QUERY, headers=bearer(READ), params={"q": "x"})

    assert len(events(caplog)) == 2  # draws below the rate


def test_mutations_are_never_sampled_out(
    client: TestClient, caplog, monkeypatch
) -> None:
    monkeypatch.setattr(audit, "sampler", lambda: 0.999)

    client.post(INDEX, headers=bearer(WRITE), json=doc())

    assert len(events(caplog)) == 1


# -- switches and resilience ---------------------------------------------------


def test_the_audit_can_be_switched_off_but_request_ids_remain(
    client: TestClient, caplog, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_AUDIT_ENABLED", "false")

    response = client.post(INDEX, headers=bearer(WRITE), json=doc())

    assert events(caplog) == []
    assert "x-request-id" in response.headers


def test_health_and_docs_are_not_audited(client: TestClient, caplog) -> None:
    client.get("/health")
    client.get("/docs")
    client.get("/openapi.json")

    assert events(caplog) == []


def test_a_failing_audit_sink_never_breaks_the_request(
    client: TestClient, caplog, monkeypatch
) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(audit.logger, "log", broken)

    response = client.post(INDEX, headers=bearer(WRITE), json=doc())

    assert response.status_code == 200
    assert "could not write the audit event" in caplog.text


def test_the_audit_level_does_not_follow_the_service_log_level() -> None:
    assert audit.logger.level == logging.INFO  # raising the app level keeps it


# -- settings ------------------------------------------------------------------


def test_audit_defaults(monkeypatch) -> None:
    for name in (
        "SEARCH_AUDIT_ENABLED",
        "SEARCH_AUDIT_READ_SAMPLE_RATE",
        "SEARCH_AUDIT_MAX_DOCUMENT_IDS",
    ):
        monkeypatch.delenv(name, raising=False)

    settings = Settings.from_env()

    assert settings.audit_enabled is True
    assert settings.audit_read_sample_rate == 0.0
    assert settings.audit_max_document_ids == DEFAULT_AUDIT_MAX_DOCUMENT_IDS == 100


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SEARCH_AUDIT_ENABLED", "perhaps"),
        ("SEARCH_AUDIT_READ_SAMPLE_RATE", "1.5"),
        ("SEARCH_AUDIT_READ_SAMPLE_RATE", "-0.1"),
        ("SEARCH_AUDIT_READ_SAMPLE_RATE", "often"),
        ("SEARCH_AUDIT_MAX_DOCUMENT_IDS", "0"),
    ],
)
def test_invalid_audit_settings_fail_loudly(monkeypatch, name, value) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        Settings.from_env()


def test_noting_outside_a_request_is_a_no_op() -> None:
    assert audit.current.get() is None

    audit.note(["doc-1"], document_count=1, authenticated=True, extra="ignored")

    assert audit.request_id() is None
