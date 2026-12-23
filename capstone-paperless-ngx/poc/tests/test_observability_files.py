"""Arquivos da camada de observabilidade: coerência com o código das ACLs.

Painéis, alertas e contadores só valem se os nomes de evento que eles consultam
existem de fato nas ACLs. Estes testes leem o código-fonte e falham quando um
evento é renomeado sem atualizar o painel, o script de contadores ou os docs.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
import yaml
from acl_stats import OCR_SERVICE, SEARCH_SERVICE

ROOT = Path(__file__).resolve().parents[2]
OBS = ROOT / "docker" / "observability"
OVERLAY = ROOT / "docker" / "docker-compose.observability.yml"
DASHBOARD = OBS / "grafana" / "dashboards" / "modernized-integration.json"
SOURCES = {
    "ocr": [
        ROOT / "poc/acl/src/paperless_ocr_acl/client.py",
        ROOT / "poc/acl/src/paperless_ocr_acl/parser.py",
    ],
    "search": [
        ROOT / "poc/search_acl/src/paperless_search_acl/client.py",
        ROOT / "poc/search_acl/src/paperless_search_acl/routing.py",
    ],
}


def emitted_events(paths: list[Path]) -> set[str]:
    """Nomes de evento passados (literal ou condicional) a ``log_event``."""
    names: set[str] = set()
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "log_event"
                and len(node.args) >= 2
            ):
                names.update(
                    sub.value
                    for sub in ast.walk(node.args[1])
                    if isinstance(sub, ast.Constant) and isinstance(sub.value, str)
                )
    return names


def dashboard() -> dict:
    return json.loads(DASHBOARD.read_text(encoding="utf-8"))


def queries() -> list[tuple[str, str, str]]:
    """(título do painel, tipo do datasource, expressão)."""
    return [
        (panel["title"], panel["datasource"]["type"], target["expr"])
        for panel in dashboard()["panels"]
        for target in panel.get("targets", [])
    ]


def _expand(pattern: str) -> list[str]:
    """``a.(b|c)_d`` -> ``a.b_d``, ``a.c_d`` (um nível de alternância por vez)."""
    group = re.search(r"\(([^()]*)\)", pattern)
    if group is None:
        return [pattern]
    return [
        name
        for option in group[1].split("|")
        for name in _expand(pattern[: group.start()] + option + pattern[group.end() :])
    ]


def event_names_in(expr: str) -> set[str]:
    """Eventos citados em ``event="x"`` ou ``event=~"a.(b|c)"`` (``.*`` = prefixo)."""
    found = set(re.findall(r'event="([^"]+)"', expr))
    for pattern in re.findall(r'event=~"([^"]+)"', expr):
        found.update(_expand(pattern))
    return found


# -- dashboard ---------------------------------------------------------------


def test_the_dashboard_is_valid_provisionable_json() -> None:
    data = dashboard()

    assert data["uid"] == "capstone-modernized-integration"
    assert data["panels"]
    ids = [panel["id"] for panel in data["panels"]]
    assert len(ids) == len(set(ids))
    assert any(v["name"] == "trace_id" for v in data["templating"]["list"])


def test_every_panel_uses_a_provisioned_datasource() -> None:
    provisioned = yaml.safe_load(
        (OBS / "grafana/provisioning/datasources/datasources.yml").read_text("utf-8")
    )["datasources"]
    uids = {(d["uid"], d["type"]) for d in provisioned}

    for panel in dashboard()["panels"]:
        if panel["type"] == "row":
            continue
        datasource = panel["datasource"]
        assert (datasource["uid"], datasource["type"]) in uids, panel["title"]
        for target in panel["targets"]:
            assert target["datasource"] == datasource


def test_the_dashboard_covers_acl_success_fallback_latency_and_search_routing() -> None:
    expressions = " ".join(expr for _, _, expr in queries())
    events = set().union(*(event_names_in(expr) for _, _, expr in queries()))

    assert {
        "acl.ocr.succeeded",
        "acl.ocr.fallback_triggered",
        "acl.ocr.attempt_succeeded",
        "acl.ocr.attempt_failed",
        "search.routing.request_routed",
        "search.routing.fallback_triggered",
        "search.acl.attempt_succeeded",
        "search.acl.attempt_failed",
    } <= events
    for needle in (
        "unwrap latency_ms",
        "search_http_request_duration_seconds_bucket",
        "search_http_requests_total",
    ):
        assert needle in expressions, needle


def test_every_event_the_dashboard_queries_is_emitted_by_the_acls() -> None:
    emitted = emitted_events(SOURCES["ocr"]) | emitted_events(SOURCES["search"])
    assert emitted, "nenhum evento encontrado no código"

    for title, kind, expr in queries():
        if kind != "loki":
            continue
        for name in event_names_in(expr):
            assert name in emitted, f"{title}: evento inexistente {name}"


def test_the_loki_queries_only_use_logql_that_loki_supports() -> None:
    """``clamp_min`` é PromQL: o Loki 3.3 recusa a expressão (parse error)."""
    for title, kind, expr in queries():
        if kind == "loki":
            assert "clamp_min" not in expr, title
            assert "histogram_quantile" not in expr, title


def test_the_trace_panel_filters_by_the_variable_on_every_origin() -> None:
    panel = next(p for p in dashboard()["panels"] if "$trace_id" in p["title"])
    expr = panel["targets"][0]["expr"]

    assert panel["type"] == "logs"
    assert '|= "$trace_id"' in expr
    for service in ("webserver", "search-service", "ocr-service"):
        assert service in expr


# -- contadores e alertas ----------------------------------------------------


def test_acl_stats_only_counts_events_the_acls_emit() -> None:
    source = (ROOT / "scripts" / "acl_stats.py").read_text(encoding="utf-8")
    counted = set(
        re.findall(r'"((?:acl\.ocr|search\.(?:acl|routing))\.[\w]+)"', source)
    )
    emitted = emitted_events(SOURCES["ocr"]) | emitted_events(SOURCES["search"])

    assert counted
    assert counted <= emitted, sorted(counted - emitted)


def test_acl_stats_service_names_match_the_loggers() -> None:
    ocr = (ROOT / "poc/acl/src/paperless_ocr_acl/observability.py").read_text("utf-8")
    search = (
        ROOT / "poc/search_acl/src/paperless_search_acl/observability.py"
    ).read_text("utf-8")

    assert f'SERVICE_NAME: Final = "{OCR_SERVICE}"' in ocr
    assert f'SERVICE_NAME: Final = "{SEARCH_SERVICE}"' in search


def test_the_prometheus_files_scrape_the_service_and_the_log_derived_metrics() -> None:
    config = yaml.safe_load((OBS / "prometheus.yml").read_text("utf-8"))

    jobs = {job["job_name"]: job for job in config["scrape_configs"]}
    assert set(jobs) == {"search-service", "acl-logs", "paperless-bff"}
    assert jobs["search-service"]["static_configs"][0]["targets"] == [
        "search-service:8002"
    ]
    assert jobs["acl-logs"]["static_configs"][0]["targets"] == ["alloy:12345"]
    assert jobs["paperless-bff"]["dns_sd_configs"] == [
        {"names": ["bff"], "type": "A", "port": 8003}
    ]


def _alert_rules() -> list[dict]:
    alerts = yaml.safe_load((OBS / "alerts.yml").read_text("utf-8"))
    return [rule for group in alerts["groups"] for rule in group["rules"]]


def test_the_alert_rules_parse_and_cover_the_service_and_the_acls() -> None:
    rules = _alert_rules()

    assert {r["alert"] for r in rules} >= {
        "SearchHighErrorRate",
        "SearchQueryLatencyP95High",
        "SearchStorageDown",
        "AclOcrFallbackRateHigh",
        "AclSearchFailureRateHigh",
        "AclOcrLatencyP95High",
        "AclSearchLatencyP95High",
    }
    for rule in rules:
        assert rule["expr"].strip() and rule["labels"]["severity"]


def test_the_alerts_only_use_metrics_the_service_or_alloy_exposes() -> None:
    allowed = {
        "search_http_requests_total",
        "search_http_request_duration_seconds_bucket",
        "search_storage_up",
        "capstone_acl_events_total",
        "capstone_acl_attempt_latency_ms_bucket",
    }
    for rule in _alert_rules():
        used = set(re.findall(r"\b(?:search|capstone)_[a-z_]+", rule["expr"]))
        assert used <= allowed, (rule["alert"], used - allowed)


def test_every_event_the_acl_alerts_query_is_emitted_by_the_acls() -> None:
    emitted = emitted_events(SOURCES["ocr"]) | emitted_events(SOURCES["search"])

    checked = 0
    for rule in _alert_rules():
        if not rule["alert"].startswith("Acl"):
            continue
        for name in event_names_in(rule["expr"]):
            assert name in emitted, f"{rule['alert']}: evento inexistente {name}"
            checked += 1
    assert checked >= 5


def test_the_alloy_metrics_are_named_like_the_alerts_expect() -> None:
    text = (OBS / "alloy.alloy").read_text("utf-8")

    assert 'prefix      = "capstone_"' in text
    assert 'name        = "acl_events_total"' in text
    assert 'name        = "acl_attempt_latency_ms"' in text
    assert 'source      = "latency_ms"' in text
    assert "paperless-(ocr|search)-acl" in text  # só as ACLs geram métricas


def test_the_loki_config_is_single_node_with_retention() -> None:
    config = yaml.safe_load((OBS / "loki.yml").read_text("utf-8"))

    assert config["auth_enabled"] is False
    assert config["limits_config"]["retention_period"] == "72h"
    assert config["compactor"]["retention_enabled"] is True


def test_alloy_keeps_high_cardinality_fields_out_of_the_labels() -> None:
    text = (OBS / "alloy.alloy").read_text("utf-8")
    labels = re.search(r"stage\.labels \{\s*values = \{(.*?)\}", text, re.S)

    assert labels is not None
    names = set(re.findall(r"(\w+)\s*=", labels[1]))
    assert names == {"service", "level", "logger", "event", "error_code", "reason"}
    assert not names & {"trace_id", "request_id", "message", "latency_ms"}
    assert 'sys.env("COMPOSE_PROJECT_NAME")' in text
    assert "unix://" not in text  # o Docker só é lido pelo proxy
    assert text.count("tcp://docker-socket-proxy:2375") == 2


# -- overlay do Compose ------------------------------------------------------


OVERLAY_DOC = yaml.safe_load(OVERLAY.read_text("utf-8"))
SERVICES = OVERLAY_DOC["services"]


def test_the_ui_ports_are_published_on_loopback_only() -> None:
    published = {
        name: service["ports"]
        for name, service in SERVICES.items()
        if "ports" in service
    }

    assert set(published) == {"prometheus", "jaeger", "grafana"}
    for name, ports in published.items():
        for port in ports:
            assert port.startswith("127.0.0.1:"), (name, port)


def test_loki_and_alloy_are_not_published() -> None:
    assert "ports" not in SERVICES["loki"]
    assert "ports" not in SERVICES["alloy"]


def test_grafana_requires_a_password_and_disables_anonymous_access() -> None:
    environment = SERVICES["grafana"]["environment"]

    assert ":?" in environment["GF_SECURITY_ADMIN_PASSWORD"]
    assert environment["GF_AUTH_ANONYMOUS_ENABLED"] == "false"
    assert environment["GF_USERS_ALLOW_SIGN_UP"] == "false"


def test_only_the_socket_proxy_mounts_the_docker_socket_read_only() -> None:
    for name, service in SERVICES.items():
        sockets = [v for v in service.get("volumes", []) if "docker.sock" in v]
        if name == "docker-socket-proxy":
            assert sockets == ["/var/run/docker.sock:/var/run/docker.sock:ro"]
        else:
            assert not sockets, name


def test_the_socket_proxy_allows_only_container_and_network_reads() -> None:
    proxy = SERVICES["docker-socket-proxy"]
    environment = {k: str(v) for k, v in proxy["environment"].items()}

    assert environment["CONTAINERS"] == "1"
    assert environment["NETWORKS"] == "1"
    assert environment["POST"] == "0"
    dangerous = {
        "EXEC", "IMAGES", "VOLUMES", "BUILD", "COMMIT", "CONFIGS", "DISTRIBUTION",
        "INFO", "NODES", "PLUGINS", "SECRETS", "SERVICES", "SESSION", "SWARM",
        "SYSTEM", "TASKS", "AUTH", "GRPC",
    }  # fmt: skip
    assert not {k for k in dangerous if environment.get(k) == "1"}
    assert "ports" not in proxy


def test_the_proxy_is_reachable_only_from_alloy_on_an_internal_network() -> None:
    assert OVERLAY_DOC["networks"]["docker-api"]["internal"] is True
    for name, service in SERVICES.items():
        on_it = "docker-api" in service.get("networks", [])
        assert on_it == (name in {"docker-socket-proxy", "alloy"}), name


def test_alloy_runs_non_root_with_no_capabilities() -> None:
    alloy = SERVICES["alloy"]

    assert alloy["user"] == "473:473"
    assert alloy["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in alloy["security_opt"]
    assert not alloy.get("privileged")


def test_the_webserver_acls_export_traces_to_jaeger() -> None:
    environment = SERVICES["webserver"]["environment"]

    assert environment["OTEL_EXPORTER_OTLP_ENDPOINT"].endswith("http://jaeger:4318}")
    assert "OTEL_SERVICE_NAME" not in environment  # cada ACL usa o próprio nome


def test_the_search_service_exports_traces_to_jaeger() -> None:
    environment = SERVICES["search-service"]["environment"]

    assert environment["OTEL_EXPORTER_OTLP_ENDPOINT"].endswith("http://jaeger:4318}")


def test_every_mounted_config_file_exists() -> None:
    for name, service in SERVICES.items():
        for volume in service.get("volumes", []):
            source = volume.split(":")[0]
            if source.startswith("./"):
                assert (OVERLAY.parent / source).exists(), (name, source)


def test_the_grafana_password_is_documented_in_env_example() -> None:
    env = (ROOT / ".env.example").read_text("utf-8")

    assert re.search(r"^GRAFANA_ADMIN_PASSWORD=\S+", env, re.M)


@pytest.mark.parametrize(
    "variable", ["GRAFANA_PORT", "PROMETHEUS_PORT", "JAEGER_UI_PORT"]
)
def test_the_port_overrides_are_documented(variable: str) -> None:
    assert variable in (ROOT / ".env.example").read_text("utf-8")


def test_alloy_extracts_the_json_from_celery_prefixed_lines() -> None:
    text = (OBS / "alloy.alloy").read_text("utf-8")

    assert "celery.redirected" in text  # o motivo do prefixo está documentado
    assert 'source = "payload"' in text  # stage.json e stage.output usam o objeto
    assert "stage.regex" in text and "(?P<payload>" in text
    assert "stage.output" in text
    assert "timestamp|ts" in text  # ACLs usam `timestamp`; o serviço usa `ts`


def test_the_alloy_payload_regex_handles_both_line_shapes() -> None:
    """O mesmo padrão do Alloy, em Python: JSON puro e linha com prefixo Celery."""
    pattern = re.compile(r'(?P<payload>\{"(?:timestamp|ts)":.*\})\s*$')
    pure = '{"ts": "2026-11-20T02:57:42.471+00:00", "message": "request completed"}'
    celery = (
        "[2026-11-19 23:57:19,990] [WARNING] [celery.redirected] [5ffa5c35] "
        '{"timestamp": "2026-11-20T02:57:19.990+00:00", "event": "acl.ocr.succeeded"}'
    )

    assert pattern.search(pure)["payload"] == pure
    assert pattern.search(celery)["payload"].startswith('{"timestamp"')
    assert pattern.search("s6-rc: service init-start") is None
