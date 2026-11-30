"""The Prometheus endpoint: format, series, label cardinality and counting."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from search_service import main as main_module
from search_service import metrics
from search_service.config import Settings
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app

WRITE = "write-secret-0123456789"
READ = "read-secret-0123456789"
SECRET_QUERY = "consulta-confidencial-9"
UNIQUE_ID = "doc-ultra-unique-4711"

INDEX = "/api/v1/search/index"
BULK = "/api/v1/search/index/bulk"
EVENTS = "/api/v1/search/events"
QUERY = "/api/v1/search/query"


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def doc(document_id: str = "a", **fields) -> dict:
    return {"document_id": document_id, "title": "titulo", "content": "texto", **fields}


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.delenv("SEARCH_SERVICE_TOKEN", raising=False)
    monkeypatch.delenv("SEARCH_METRICS_ENABLED", raising=False)
    monkeypatch.setenv("SEARCH_SERVICE_READ_TOKEN", READ)
    monkeypatch.setenv("SEARCH_SERVICE_WRITE_TOKEN", WRITE)
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    return TestClient(app)


def scrape(client: TestClient) -> str:
    response = client.get("/metrics")
    assert response.status_code == 200
    return response.text


def sample(text: str, name: str, **labels: str) -> float:
    """The value of one series, or 0.0 when it does not exist yet."""
    for family in text_string_to_metric_families(text):
        for item in family.samples:
            if item.name == name and item.labels == labels:
                return item.value
    return 0.0


# -- the endpoint ------------------------------------------------------------


def test_metrics_answers_200_in_the_prometheus_text_format(client: TestClient) -> None:
    response = client.get("/metrics")

    assert response.status_code == 200
    assert (
        response.headers["content-type"] == "text/plain; version=0.0.4; charset=utf-8"
    )
    assert "# HELP search_http_requests_total" in response.text
    assert "# TYPE search_http_request_duration_seconds histogram" in response.text
    assert list(text_string_to_metric_families(response.text))  # parses cleanly


def test_the_key_metrics_are_present_after_traffic(client: TestClient) -> None:
    client.post(INDEX, headers=bearer(WRITE), json=doc("a"))
    client.get(QUERY, headers=bearer(READ), params={"q": "titulo"})
    client.get(QUERY)

    text = scrape(client)

    for name in (
        "search_http_requests_total",
        "search_http_request_duration_seconds_bucket",
        "search_http_request_duration_seconds_count",
        "search_http_request_duration_seconds_sum",
        "search_index_operations_total",
        "search_query_matches_bucket",
        "search_query_matches_count",
        "search_storage_up",
        "search_service_info",
    ):
        assert re.search(rf"^{name}(\{{| )", text, re.M), name


def test_process_metrics_are_exposed_where_the_platform_has_them(
    client: TestClient,
) -> None:
    text = scrape(client)

    if not hasattr(__import__("os"), "getpid") or not __import__("os").path.exists(
        "/proc"
    ):
        pytest.skip("no /proc on this platform")
    assert "process_resident_memory_bytes" in text
    assert "process_open_fds" in text


def test_the_endpoint_is_public_like_health(client: TestClient) -> None:
    assert client.get("/metrics").status_code == 200  # no Authorization header


def test_metrics_can_be_disabled(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_METRICS_ENABLED", "false")

    response = client.get("/metrics")

    assert response.status_code == 404
    assert response.json()["code"] == "metrics_disabled"


def test_the_setting_defaults_to_enabled_and_validates(monkeypatch) -> None:
    monkeypatch.delenv("SEARCH_METRICS_ENABLED", raising=False)
    assert Settings.from_env().metrics_enabled is True

    monkeypatch.setenv("SEARCH_METRICS_ENABLED", "maybe")
    with pytest.raises(ValueError, match="SEARCH_METRICS_ENABLED"):
        Settings.from_env()


# -- request counts and durations --------------------------------------------


def test_requests_are_counted_by_method_route_and_status(client: TestClient) -> None:
    before = scrape(client)
    labels = {"method": "GET", "route": QUERY}

    client.get(QUERY, headers=bearer(READ), params={"q": "x"})
    client.get(QUERY, headers=bearer(READ), params={"q": "x"})
    client.get(QUERY, headers=bearer("wrong"), params={"q": "x"})
    client.get(QUERY, headers=bearer(READ), params={"q": ""})
    after = scrape(client)

    def delta(status: str) -> float:
        name = "search_http_requests_total"
        return sample(after, name, **labels, status=status) - sample(
            before, name, **labels, status=status
        )

    assert (delta("200"), delta("401"), delta("422")) == (2, 1, 1)


def test_refusals_from_the_outer_layers_are_counted_too(
    client: TestClient, monkeypatch
) -> None:
    before = scrape(client)
    monkeypatch.setenv("SEARCH_MAX_BODY_BYTES", "20")
    monkeypatch.setenv("SEARCH_MAX_QUERY_STRING_BYTES", "30")
    client.post(INDEX, headers=bearer(WRITE), content=b"x" * 40)
    client.get(QUERY, headers=bearer(READ), params={"q": "a" * 40})
    after = scrape(client)

    name = "search_http_requests_total"
    for route, method, status in ((INDEX, "POST", "413"), (QUERY, "GET", "414")):
        labels = {"method": method, "route": route, "status": status}
        assert sample(after, name, **labels) - sample(before, name, **labels) == 1


def test_the_duration_histogram_records_each_request(client: TestClient) -> None:
    before = scrape(client)
    labels = {"method": "GET", "route": QUERY}

    for _ in range(3):
        client.get(QUERY, headers=bearer(READ), params={"q": "x"})
    after = scrape(client)

    count = "search_http_request_duration_seconds_count"
    total = "search_http_request_duration_seconds_sum"
    assert sample(after, count, **labels) - sample(before, count, **labels) == 3
    assert sample(after, total, **labels) > sample(before, total, **labels)
    inf = "search_http_request_duration_seconds_bucket"
    assert sample(after, inf, **labels, le="+Inf") == sample(after, count, **labels)


def test_an_unhandled_error_is_counted_as_a_500(
    client: TestClient, monkeypatch
) -> None:
    async def explode(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(routes.repo, "index", explode)
    before = scrape(client)

    response = client.post(INDEX, headers=bearer(WRITE), json=doc())

    after = scrape(client)
    labels = {"method": "POST", "route": INDEX, "status": "500"}
    assert response.status_code == 500
    assert (
        sample(after, "search_http_requests_total", **labels)
        - sample(before, "search_http_requests_total", **labels)
        == 1
    )


# -- index operations and query results --------------------------------------


def operations(text: str) -> dict[tuple[str, str], float]:
    found: dict[tuple[str, str], float] = {}
    for family in text_string_to_metric_families(text):
        for item in family.samples:
            if item.name == "search_index_operations_total":
                found[(item.labels["operation"], item.labels["outcome"])] = item.value
    return found


def test_index_operations_are_counted_by_outcome(client: TestClient) -> None:
    before = operations(scrape(client))

    client.post(INDEX, headers=bearer(WRITE), json=doc("a"))
    client.post(
        BULK,
        headers=bearer(WRITE),
        json={"documents": [doc("b"), doc("c"), {"document_id": "d", "title": ""}]},
    )
    client.post(
        EVENTS,
        headers=bearer(WRITE),
        json={
            "type": "document.deleted",
            "document_id": "b",
            "version": "2026-01-01T10:00:00Z",
        },
    )
    client.post(
        EVENTS,
        headers=bearer(WRITE),
        json={
            "type": "document.deleted",
            "document_id": "b",
            "version": "2025-01-01T10:00:00Z",
        },
    )
    client.delete(f"{INDEX}/c", headers=bearer(WRITE))
    client.delete(f"{INDEX}/c", headers=bearer(WRITE))
    after = operations(scrape(client))

    def delta(operation: str, outcome: str) -> float:
        key = (operation, outcome)
        return after.get(key, 0) - before.get(key, 0)

    assert delta("index", "success") == 1
    assert delta("bulk_item", "success") == 2
    assert delta("bulk_item", "failure") == 1
    assert delta("change_event", "success") == 1
    assert delta("change_event", "ignored") == 1
    assert delta("delete", "success") == 1
    assert delta("delete", "not_found") == 1


def test_a_failing_index_write_is_counted_as_a_failure(
    client: TestClient, monkeypatch
) -> None:
    async def explode(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(routes.repo, "index", explode)
    before = operations(scrape(client))

    client.post(INDEX, headers=bearer(WRITE), json=doc())

    after = operations(scrape(client))
    assert after.get(("index", "failure"), 0) - before.get(("index", "failure"), 0) == 1


def test_a_failing_change_event_is_counted_as_a_failure(
    client: TestClient, monkeypatch
) -> None:
    async def explode(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(routes.repo, "apply_change", explode)
    before = operations(scrape(client))
    event = {
        "type": "document.deleted",
        "document_id": "a",
        "version": "2026-01-01T10:00:00Z",
    }

    failing = TestClient(app, raise_server_exceptions=False)
    response = failing.post("/api/v1/search/events", headers=bearer(WRITE), json=event)

    after = operations(scrape(client))
    assert response.status_code == 500
    key = ("change_event", "failure")
    assert after.get(key, 0) - before.get(key, 0) == 1


def test_rejected_requests_do_not_count_as_index_operations(
    client: TestClient,
) -> None:
    before = operations(scrape(client))

    client.post(INDEX, headers=bearer(READ), json=doc())  # 403
    client.post(INDEX, headers=bearer(WRITE), json={"title": "sem id"})  # 422

    assert operations(scrape(client)) == before


def test_the_query_histogram_observes_the_number_of_matches(
    client: TestClient,
) -> None:
    for number in range(3):
        client.post(INDEX, headers=bearer(WRITE), json=doc(f"d{number}"))
    before = scrape(client)

    client.get(QUERY, headers=bearer(READ), params={"q": "titulo"})  # 3 matches
    client.get(QUERY, headers=bearer(READ), params={"q": "inexistente"})  # 0 matches
    after = scrape(client)

    def delta(name: str, **labels: str) -> float:
        return sample(after, name, **labels) - sample(before, name, **labels)

    assert delta("search_query_matches_count") == 2
    assert delta("search_query_matches_sum") == 3
    assert delta("search_query_matches_bucket", le="0.0") == 1
    assert delta("search_query_matches_bucket", le="5.0") == 2


# -- storage -----------------------------------------------------------------


def test_storage_up_follows_the_ping(client: TestClient, monkeypatch) -> None:
    assert sample(scrape(client), "search_storage_up") == 1.0

    async def broken() -> bool:
        return False

    monkeypatch.setattr(main_module.repo, "ping", broken)

    assert sample(scrape(client), "search_storage_up") == 0.0


def test_the_info_series_carries_the_version(client: TestClient) -> None:
    text = scrape(client)

    assert sample(text, "search_service_info", version=app.version) == 1.0


# -- cardinality -------------------------------------------------------------


def test_no_series_carries_a_query_text_document_id_or_secret(
    client: TestClient,
) -> None:
    client.post(INDEX, headers=bearer(WRITE), json=doc(UNIQUE_ID))
    client.get(QUERY, headers=bearer(READ), params={"q": SECRET_QUERY, "tags": "x"})
    client.delete(f"{INDEX}/{UNIQUE_ID}", headers=bearer(WRITE))
    client.delete(f"{INDEX}/another-unique-id", headers=bearer(WRITE))
    client.get(f"/scanner/{UNIQUE_ID}/probe")
    client.get(QUERY, headers=bearer("attacker-guess-0123456789"), params={"q": "x"})

    text = scrape(client)

    for forbidden in (
        UNIQUE_ID,
        "another-unique-id",
        SECRET_QUERY,
        READ,
        WRITE,
        "scanner",
    ):
        assert forbidden not in text, forbidden
    assert "attacker-guess" not in text


def test_the_delete_route_is_labelled_by_template(client: TestClient) -> None:
    client.delete(f"{INDEX}/some-id", headers=bearer(WRITE))
    client.delete(f"{INDEX}/other-id", headers=bearer(WRITE))

    text = scrape(client)

    assert (
        sample(
            text,
            "search_http_requests_total",
            method="DELETE",
            route="/api/v1/search/index/{document_id}",
            status="404",
        )
        >= 2
    )


def test_unknown_paths_share_one_route_label(client: TestClient) -> None:
    for number in range(20):
        client.get(f"/nothing/{number}")
        client.get(f"/api/v1/search/nothing/{number}", headers=bearer(READ))

    routes_seen = {
        item.labels["route"]
        for family in text_string_to_metric_families(scrape(client))
        for item in family.samples
        if item.name == "search_http_requests_total"
    }

    assert metrics.UNMATCHED in routes_seen
    assert not any("nothing" in route for route in routes_seen)
    assert len(routes_seen) <= 12


def test_the_label_values_are_a_closed_set(client: TestClient) -> None:
    client.post(INDEX, headers=bearer(WRITE), json=doc("a"))
    client.get(QUERY, headers=bearer(READ), params={"q": "x"})

    allowed = {
        "/api/v1/search/index",
        "/api/v1/search/index/bulk",
        "/api/v1/search/index/{document_id}",
        "/api/v1/search/events",
        "/api/v1/search/query",
        "/api/v1/search/reconcile",
        "/health",
        "/metrics",
        "/openapi.json",
        "/docs",
        metrics.UNMATCHED,
    }
    for family in text_string_to_metric_families(scrape(client)):
        for item in family.samples:
            assert set(item.labels) <= {
                "method",
                "route",
                "status",
                "operation",
                "outcome",
                "version",
                "le",
                "quantile",
            }
            if "route" in item.labels:
                assert item.labels["route"] in allowed


def test_route_label_helper() -> None:
    assert metrics.route_label({"path": "/health", "method": "GET"}) == "/health"
    assert (
        metrics.route_label({"path": "/api/v1/search/index/abc", "method": "DELETE"})
        == "/api/v1/search/index/{document_id}"
    )
    assert metrics.route_label({"path": "/x/y", "method": "GET"}) == "unmatched"
    assert (
        metrics.route_label({"path": "/api/v1/search/query", "method": "POST"})
        == "unmatched"
    )


def test_scraping_is_not_logged_as_an_info_line(client: TestClient, caplog) -> None:
    caplog.set_level(logging.INFO, logger="search_service")

    client.get("/metrics")

    assert not [r for r in caplog.records if r.name == "search_service.request"]


# -- the example observability files ---------------------------------------


OBSERVABILITY = Path(__file__).resolve().parent.parent / "docs" / "observability"


def _referenced_metrics(expression: str) -> set[str]:
    return set(re.findall(r"\bsearch_[a-z_]+", expression))


def _exposed_names() -> set[str]:
    names: set[str] = set()
    for family in metrics.registry.collect():
        names.add(family.name)
        names.update(item.name for item in family.samples)
    return names


def test_the_example_prometheus_config_scrapes_metrics() -> None:
    config = yaml.safe_load((OBSERVABILITY / "prometheus.yml").read_text("utf-8"))

    (job,) = config["scrape_configs"]
    assert job["job_name"] == "search-service"
    assert job["metrics_path"] == "/metrics"
    assert job["static_configs"][0]["targets"] == ["search-service:8002"]


def test_the_example_alerts_parse_and_only_use_exposed_metrics() -> None:
    document = yaml.safe_load((OBSERVABILITY / "alerts.yml").read_text("utf-8"))
    rules = [rule for group in document["groups"] for rule in group["rules"]]

    assert {rule["alert"] for rule in rules} >= {
        "SearchHighErrorRate",
        "SearchQueryLatencyP95High",
        "SearchStorageDown",
    }
    exposed = _exposed_names()
    for rule in rules:
        assert rule["expr"].strip() and rule["labels"]["severity"]
        for name in _referenced_metrics(rule["expr"]):
            assert name in exposed, f"{rule['alert']} uses unknown metric {name}"
