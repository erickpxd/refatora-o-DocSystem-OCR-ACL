"""The service token model: scopes, rotation, challenges and secret hygiene."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from fastapi.testclient import TestClient

from search_service import auth as auth_module
from search_service.config import Settings
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app

READ = "read-secret-0123456789"
WRITE = "write-secret-0123456789"
SHARED = "shared-secret-0123456789"

QUERY = ("get", "/api/v1/search/query", {"params": {"q": "x"}})
INDEX = (
    "post",
    "/api/v1/search/index",
    {"json": {"document_id": "d1", "title": "t", "content": "c"}},
)
BULK = (
    "post",
    "/api/v1/search/index/bulk",
    {"json": {"documents": [{"document_id": "d1", "title": "t", "content": "c"}]}},
)
EVENTS = (
    "post",
    "/api/v1/search/events",
    {
        "json": {
            "type": "document.deleted",
            "document_id": "d1",
            "version": "2026-01-01T10:00:00Z",
        }
    },
)
RECONCILE = ("get", "/api/v1/search/reconcile", {})
DELETE = ("delete", "/api/v1/search/index/d1", {})

READ_OPERATIONS = [QUERY]
WRITE_OPERATIONS = [INDEX, BULK, EVENTS, RECONCILE, DELETE]
ALL_OPERATIONS = READ_OPERATIONS + WRITE_OPERATIONS


def ids(operations: list[tuple[str, str, dict[str, Any]]]) -> list[str]:
    return [f"{method}-{path}" for method, path, _ in operations]


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    for name in (
        "SEARCH_SERVICE_TOKEN",
        "SEARCH_SERVICE_READ_TOKEN",
        "SEARCH_SERVICE_WRITE_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    return TestClient(app)


def configure(monkeypatch, **tokens: str) -> None:
    for name, value in tokens.items():
        monkeypatch.setenv(f"SEARCH_SERVICE_{name.upper()}", value)


def send(client: TestClient, operation, token: str | None = None):
    method, path, kwargs = operation
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    return client.request(method, path, headers=headers, **kwargs)


# -- configuration ---------------------------------------------------------------


def test_each_variable_is_parsed_into_its_own_list(monkeypatch) -> None:
    configure(monkeypatch, token=SHARED, read_token="r1, r2", write_token=" w1 ,, ")

    settings = Settings.from_env()

    assert settings.legacy_tokens == (SHARED,)
    assert settings.read_tokens == ("r1", "r2")
    assert settings.write_tokens == ("w1",)


def test_unset_and_blank_variables_mean_no_secret(client, monkeypatch) -> None:
    configure(monkeypatch, token="  ", read_token=",")

    settings = Settings.from_env()

    assert settings.legacy_tokens == settings.read_tokens == settings.write_tokens == ()


# -- scopes ----------------------------------------------------------------------


@pytest.mark.parametrize("operation", WRITE_OPERATIONS, ids=ids(WRITE_OPERATIONS))
def test_the_write_token_unlocks_every_write_operation(
    client, monkeypatch, operation
) -> None:
    configure(monkeypatch, read_token=READ, write_token=WRITE)

    response = send(client, operation, WRITE)

    assert response.status_code not in (401, 403, 503)


def test_the_read_token_unlocks_query(client, monkeypatch) -> None:
    configure(monkeypatch, read_token=READ, write_token=WRITE)

    assert send(client, QUERY, READ).status_code == 200


@pytest.mark.parametrize("operation", WRITE_OPERATIONS, ids=ids(WRITE_OPERATIONS))
def test_the_read_token_cannot_write(client, monkeypatch, operation) -> None:
    configure(monkeypatch, read_token=READ, write_token=WRITE)

    response = send(client, operation, READ)

    assert response.status_code == 403
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["www-authenticate"] == (
        'Bearer realm="search-service", error="insufficient_scope", '
        'scope="search:write"'
    )
    assert response.json()["type"] == "urn:paperless-search:problem:insufficient-scope"
    assert "search:write" in response.json()["detail"]


def test_the_write_token_cannot_query(client, monkeypatch) -> None:
    configure(monkeypatch, read_token=READ, write_token=WRITE)

    response = send(client, QUERY, WRITE)

    assert response.status_code == 403
    assert response.headers["www-authenticate"].endswith(
        'error="insufficient_scope", scope="search:read"'
    )


def test_a_denied_write_does_not_change_the_index(client, monkeypatch) -> None:
    configure(monkeypatch, read_token=READ, write_token=WRITE)

    assert send(client, INDEX, READ).status_code == 403

    assert send(client, QUERY, READ).json()["total"] == 0
    assert send(client, INDEX, WRITE).status_code == 200


@pytest.mark.parametrize("operation", ALL_OPERATIONS, ids=ids(ALL_OPERATIONS))
def test_the_shared_token_still_grants_both_scopes(
    client, monkeypatch, operation
) -> None:
    configure(monkeypatch, token=SHARED)

    assert send(client, operation, SHARED).status_code not in (401, 403, 503)


def test_the_shared_token_works_beside_scoped_tokens(client, monkeypatch) -> None:
    configure(monkeypatch, token=SHARED, read_token=READ, write_token=WRITE)

    assert send(client, INDEX, SHARED).status_code == 200
    assert send(client, QUERY, SHARED).status_code == 200
    assert send(client, QUERY, READ).status_code == 200
    assert send(client, INDEX, READ).status_code == 403


def test_one_value_in_both_variables_grants_both_scopes(client, monkeypatch) -> None:
    configure(monkeypatch, read_token=READ, write_token=READ)

    assert send(client, INDEX, READ).status_code == 200
    assert send(client, QUERY, READ).status_code == 200


# -- 401: wrong, empty and missing tokens ------------------------------------------


@pytest.mark.parametrize("operation", ALL_OPERATIONS, ids=ids(ALL_OPERATIONS))
def test_a_wrong_token_is_401_with_an_invalid_token_challenge(
    client, monkeypatch, operation
) -> None:
    configure(monkeypatch, read_token=READ, write_token=WRITE)

    response = send(client, operation, "not-the-secret")

    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["www-authenticate"] == (
        'Bearer realm="search-service", error="invalid_token"'
    )
    assert response.json() == {
        "type": "urn:paperless-search:problem:token-invalid",
        "title": "Invalid token",
        "status": 401,
        "detail": "Token ausente ou inválido.",
    }


@pytest.mark.parametrize("operation", ALL_OPERATIONS, ids=ids(ALL_OPERATIONS))
def test_a_missing_token_is_401_with_a_bare_challenge(
    client, monkeypatch, operation
) -> None:
    configure(monkeypatch, read_token=READ, write_token=WRITE)

    response = send(client, operation)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer realm="search-service"'
    assert response.json()["type"] == "urn:paperless-search:problem:token-missing"


@pytest.mark.parametrize("header", ["Bearer ", "Bearer", "Bearer    ", ""])
def test_an_empty_token_is_never_accepted(client, monkeypatch, header) -> None:
    configure(monkeypatch, read_token=READ, write_token=WRITE)

    response = client.get(
        QUERY[1], params={"q": "x"}, headers={"Authorization": header}
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer ")


def test_a_blank_entry_in_the_list_never_matches_an_empty_token(
    client, monkeypatch
) -> None:
    configure(monkeypatch, read_token=f"{READ},,", write_token=WRITE)

    response = client.get(
        QUERY[1], params={"q": "x"}, headers={"Authorization": "Bearer "}
    )

    assert response.status_code == 401


@pytest.mark.parametrize("scheme", ["Basic", "Token", "bearerx"])
def test_other_authorization_schemes_are_401(client, monkeypatch, scheme) -> None:
    configure(monkeypatch, read_token=READ, write_token=WRITE)

    response = client.get(
        QUERY[1], params={"q": "x"}, headers={"Authorization": f"{scheme} {READ}"}
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer ")


def test_the_scheme_name_is_case_insensitive(client, monkeypatch) -> None:
    configure(monkeypatch, read_token=READ)

    response = client.get(
        QUERY[1], params={"q": "x"}, headers={"Authorization": f"bearer {READ}"}
    )

    assert response.status_code == 200


def test_a_non_ascii_token_is_401_not_a_server_error(client, monkeypatch) -> None:
    configure(monkeypatch, read_token=READ, write_token=WRITE)

    response = client.get(
        QUERY[1],
        params={"q": "x"},
        headers={"Authorization": "Bearer sécrèt-ñ".encode("latin-1")},
    )

    assert response.status_code == 401


def test_a_token_that_only_shares_a_prefix_is_rejected(client, monkeypatch) -> None:
    configure(monkeypatch, read_token=READ)

    assert send(client, QUERY, READ[:-1]).status_code == 401
    assert send(client, QUERY, READ + "x").status_code == 401


# -- 503: misconfiguration only ------------------------------------------------------


@pytest.mark.parametrize("operation", ALL_OPERATIONS, ids=ids(ALL_OPERATIONS))
def test_no_configured_secret_at_all_is_503(client, operation) -> None:
    for token in (None, "anything"):
        response = send(client, operation, token)

        assert response.status_code == 503
        assert response.headers["content-type"] == "application/problem+json"
        assert "www-authenticate" not in response.headers
        body = response.json()
        assert body["type"] == "urn:paperless-search:problem:token-not-configured"
        assert body["status"] == 503


def test_a_scope_without_a_secret_is_503_for_that_scope_only(
    client, monkeypatch
) -> None:
    configure(monkeypatch, write_token=WRITE)

    unconfigured = send(client, QUERY, WRITE)
    configured = send(client, INDEX, WRITE)

    assert unconfigured.status_code == 503
    assert "search:read" in unconfigured.json()["detail"]
    assert configured.status_code == 200


def test_a_wrong_token_is_401_not_503_once_the_scope_is_configured(
    client, monkeypatch
) -> None:
    configure(monkeypatch, read_token=READ)

    assert send(client, QUERY, "nope").status_code == 401


def test_the_503_body_names_the_scope_but_not_a_secret(client, monkeypatch) -> None:
    configure(monkeypatch, write_token=WRITE)

    body = send(client, QUERY, WRITE).text

    assert WRITE not in body


def test_health_needs_no_token_in_any_configuration(client, monkeypatch) -> None:
    assert client.get("/health").status_code == 200
    configure(monkeypatch, read_token=READ)
    assert client.get("/health").status_code == 200


# -- rotation ----------------------------------------------------------------------


def test_old_and_new_secrets_are_accepted_together_during_a_rotation(
    client, monkeypatch
) -> None:
    configure(monkeypatch, read_token="old-read,new-read", write_token="old-w,new-w")

    for token in ("old-read", "new-read"):
        assert send(client, QUERY, token).status_code == 200
    for token in ("old-w", "new-w"):
        assert send(client, INDEX, token).status_code == 200
    assert send(client, INDEX, "old-read").status_code == 403


def test_the_old_secret_stops_working_when_it_is_dropped(client, monkeypatch) -> None:
    configure(monkeypatch, write_token="old-w,new-w")
    assert send(client, INDEX, "old-w").status_code == 200

    configure(monkeypatch, write_token="new-w")

    assert send(client, INDEX, "old-w").status_code == 401
    assert send(client, INDEX, "new-w").status_code == 200


def test_rotating_the_shared_token_into_scoped_ones_keeps_clients_working(
    client, monkeypatch
) -> None:
    configure(monkeypatch, token=SHARED)
    assert send(client, INDEX, SHARED).status_code == 200

    configure(monkeypatch, read_token=READ, write_token=WRITE)
    assert send(client, INDEX, SHARED).status_code == 200  # dual-accept window
    assert send(client, INDEX, WRITE).status_code == 200

    monkeypatch.delenv("SEARCH_SERVICE_TOKEN")
    assert send(client, INDEX, SHARED).status_code == 401
    assert send(client, QUERY, READ).status_code == 200


# -- constant-time comparison --------------------------------------------------------


def test_secrets_are_compared_with_hmac_compare_digest(client, monkeypatch) -> None:
    configure(monkeypatch, read_token=READ, write_token=WRITE)
    compared: list[tuple[bytes, bytes]] = []
    real = auth_module.hmac.compare_digest

    def spy(left: bytes, right: bytes) -> bool:
        compared.append((left, right))
        return real(left, right)

    monkeypatch.setattr(auth_module.hmac, "compare_digest", spy)

    assert send(client, QUERY, READ).status_code == 200
    assert compared
    assert all(isinstance(left, bytes) for left, _ in compared)


def test_every_configured_secret_is_compared_with_no_early_exit(
    client, monkeypatch
) -> None:
    configure(monkeypatch, token=SHARED, read_token="r1,r2", write_token="w1,w2")
    compared: list[bytes] = []
    real = auth_module.hmac.compare_digest

    def spy(left: bytes, right: bytes) -> bool:
        compared.append(right)
        return real(left, right)

    monkeypatch.setattr(auth_module.hmac, "compare_digest", spy)

    # The very first candidate matches, yet all of them are still compared.
    send(client, QUERY, "r1")
    first = len(compared)
    compared.clear()
    send(client, QUERY, "no-match")

    # r1, r2, w1, w2 and the shared secret once per scope.
    assert first == len(compared) == 6


def test_the_comparison_is_not_python_string_equality() -> None:
    source = auth_module.__loader__.get_source(auth_module.__name__)  # type: ignore[union-attr]

    assert source is not None
    assert "compare_digest" in source
    assert "== token" not in source and "token ==" not in source


# -- no secret in logs or errors -------------------------------------------------------


def test_secrets_never_reach_logs_or_responses(client, monkeypatch, caplog) -> None:
    configure(monkeypatch, token=SHARED, read_token=READ, write_token=WRITE)
    attempt = "attacker-guess-0123456789"
    bodies: list[str] = []

    with caplog.at_level(logging.DEBUG):
        for operation in ALL_OPERATIONS:
            for token in (None, attempt, READ, WRITE):
                response = send(client, operation, token)
                bodies.append(response.text + str(dict(response.headers)))
        monkeypatch.delenv("SEARCH_SERVICE_READ_TOKEN")
        monkeypatch.delenv("SEARCH_SERVICE_WRITE_TOKEN")
        monkeypatch.delenv("SEARCH_SERVICE_TOKEN")
        bodies.append(send(client, QUERY, attempt).text)

    haystack = caplog.text + "".join(bodies)
    for secret in (SHARED, READ, WRITE, attempt):
        assert secret not in caplog.text, "a secret was logged"
    assert SHARED not in haystack
    assert attempt not in haystack
    assert "auth" in caplog.text  # denials are logged, just without the secret


def test_denials_are_logged_with_the_reason(client, monkeypatch, caplog) -> None:
    configure(monkeypatch, read_token=READ, write_token=WRITE)

    with caplog.at_level(logging.WARNING, logger="search_service.auth"):
        send(client, INDEX)
        send(client, INDEX, "bad")
        send(client, INDEX, READ)

    messages = [record.getMessage() for record in caplog.records]
    assert any("no bearer token" in message for message in messages)
    assert any("unknown token" in message for message in messages)
    assert any("lacks scope search:write" in message for message in messages)


def test_the_startup_log_has_counts_but_no_secrets(monkeypatch, caplog, tmp_path):
    configure(monkeypatch, token=SHARED, read_token=f"{READ},{READ}-2")
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))

    with caplog.at_level(logging.INFO, logger="search_service.main"):
        with TestClient(app):
            pass

    assert "read=2 write=0 shared(read+write)=1" in caplog.text
    for secret in (SHARED, READ):
        assert secret not in caplog.text


def test_only_the_shared_token_triggers_a_startup_warning(
    monkeypatch, caplog, tmp_path
) -> None:
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))

    with caplog.at_level(logging.WARNING, logger="search_service.main"):
        configure(monkeypatch, token=SHARED)
        with TestClient(app):
            pass
        assert "grants read and write" in caplog.text
        caplog.clear()
        configure(monkeypatch, read_token=READ, write_token=WRITE)
        with TestClient(app):
            pass
        assert "grants read and write" not in caplog.text
