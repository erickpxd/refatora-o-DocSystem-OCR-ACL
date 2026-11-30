"""The standalone Compose file: hardening, environment and drift guards."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from search_service.config import Settings

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text("utf-8"))
DEBUG = yaml.safe_load((ROOT / "docker-compose.debug.yml").read_text("utf-8"))
SERVICE: dict[str, Any] = COMPOSE["services"]["search-service"]


def env_file(name: str = ".env.example") -> dict[str, str]:
    """Active (uncommented) KEY=value lines."""
    values: dict[str, str] = {}
    for line in (ROOT / name).read_text("utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def documented_env_names(name: str = ".env.example") -> set[str]:
    """Every KEY in the file, commented or not."""
    return set(
        re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", (ROOT / name).read_text("utf-8"), re.M)
    )


def service_env_names() -> set[str]:
    source = (ROOT / "src" / "search_service" / "config.py").read_text("utf-8")
    return set(re.findall(r'"(SEARCH_[A-Z_]+)"', source))


# -- hardening -------------------------------------------------------------


def test_the_container_is_hardened() -> None:
    assert SERVICE["read_only"] is True
    assert SERVICE["cap_drop"] == ["ALL"]
    assert "cap_add" not in SERVICE
    assert "no-new-privileges:true" in SERVICE["security_opt"]
    assert SERVICE["user"] == "10002:10002"
    assert SERVICE["restart"] == "unless-stopped"
    assert SERVICE["init"] is True
    assert "privileged" not in SERVICE
    assert "network_mode" not in SERVICE


def test_the_only_writable_places_are_the_data_volume_and_a_noexec_tmpfs() -> None:
    assert SERVICE["volumes"] == ["searchdata:/data"]
    (tmpfs,) = SERVICE["tmpfs"]
    assert tmpfs.startswith("/tmp:")
    assert {"noexec", "nosuid", "nodev"} <= set(tmpfs.split(":")[1].split(","))
    assert "searchdata" in COMPOSE["volumes"]


def test_the_user_matches_the_image() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text("utf-8")

    assert "useradd -u 10002" in dockerfile
    assert "USER appuser" in dockerfile


def test_resources_are_limited() -> None:
    limits = SERVICE["deploy"]["resources"]["limits"]

    assert set(limits) == {"cpus", "memory", "pids"}
    assert limits["pids"] > 0
    assert "SEARCH_SERVICE_MEMORY_LIMIT" in limits["memory"]
    assert "SEARCH_SERVICE_CPUS" in str(limits["cpus"])


def test_the_service_is_not_published_on_the_host() -> None:
    assert "ports" not in SERVICE
    assert SERVICE["expose"] == ["8002"]
    assert SERVICE["networks"] == ["backend"]
    assert str(COMPOSE["networks"]["backend"]["internal"]).startswith("${")
    assert COMPOSE["networks"]["backend"]["internal"].endswith(":-true}")


def test_the_healthcheck_probes_the_health_endpoint() -> None:
    check = SERVICE["healthcheck"]

    assert check["test"][0] == "CMD"
    assert "http://localhost:8002/health" in check["test"][-1]
    assert {"interval", "timeout", "retries", "start_period"} <= set(check)


def test_logs_are_rotated_because_they_carry_the_audit_trail() -> None:
    options = SERVICE["logging"]["options"]

    assert SERVICE["logging"]["driver"] == "json-file"
    assert options["max-size"] and options["max-file"]


def test_the_names_match_the_monolith_for_layering() -> None:
    assert "search-service" in COMPOSE["services"]
    assert "backend" in COMPOSE["networks"]
    assert "searchdata" in COMPOSE["volumes"]
    assert SERVICE["environment"]["SEARCH_SERVICE_DB_PATH"].startswith(
        "${SEARCH_SERVICE_DB_PATH:-/data/"
    )


# -- the debug override ----------------------------------------------------


def test_the_debug_override_publishes_on_loopback_only() -> None:
    (port,) = DEBUG["services"]["search-service"]["ports"]

    assert port.startswith("127.0.0.1:")
    assert port.endswith(":8002")
    assert "0.0.0.0" not in port
    assert "debug" in DEBUG["networks"]
    assert "internal" not in DEBUG["networks"]["debug"]
    assert DEBUG["services"]["search-service"]["networks"] == ["backend", "debug"]


# -- environment -----------------------------------------------------------


def test_both_secrets_are_required_and_the_shared_one_is_optional() -> None:
    environment = SERVICE["environment"]

    assert ":?" in environment["SEARCH_SERVICE_READ_TOKEN"]
    assert ":?" in environment["SEARCH_SERVICE_WRITE_TOKEN"]
    assert environment["SEARCH_SERVICE_TOKEN"] == "${SEARCH_SERVICE_TOKEN:-}"


def test_every_setting_the_service_reads_is_passed_through_compose() -> None:
    passed = {name for name in SERVICE["environment"] if name.startswith("SEARCH_")}

    assert service_env_names() <= passed, service_env_names() - passed
    assert passed <= service_env_names(), passed - service_env_names()


def test_every_setting_is_documented_in_env_example() -> None:
    documented = documented_env_names()

    missing = service_env_names() - documented
    assert not missing, f".env.example lacks {sorted(missing)}"
    compose_vars = {
        "COMPOSE_PROJECT_NAME",
        "SEARCH_SERVICE_IMAGE",
        "SEARCH_SERVICE_CPUS",
        "SEARCH_SERVICE_MEMORY_LIMIT",
        "SEARCH_SERVICE_DEBUG_PORT",
        "SEARCH_SERVICE_BUILD_CONTEXT",
        "SEARCH_BACKEND_INTERNAL",
    }
    assert compose_vars <= documented, compose_vars - documented


def test_every_variable_the_compose_file_interpolates_is_documented() -> None:
    text = (ROOT / "docker-compose.yml").read_text("utf-8")
    used = set(re.findall(r"\$\{([A-Z][A-Z0-9_]+)", text))

    assert used <= documented_env_names(), used - documented_env_names()


def test_env_example_has_the_required_secrets_as_placeholders() -> None:
    active = env_file()

    assert active["SEARCH_SERVICE_READ_TOKEN"].startswith("change-me")
    assert active["SEARCH_SERVICE_WRITE_TOKEN"].startswith("change-me")
    assert active["SEARCH_SERVICE_READ_TOKEN"] != active["SEARCH_SERVICE_WRITE_TOKEN"]
    assert active["SEARCH_SERVICE_DB_PATH"] == "/data/search.db"


def test_env_example_values_are_valid_and_equal_to_the_service_defaults(
    monkeypatch,
) -> None:
    """Uncommenting every documented line must not change behaviour."""
    text = (ROOT / ".env.example").read_text("utf-8")
    uncommented = re.findall(r"^#?\s*(SEARCH_[A-Z_]+)=(.*)$", text, re.M)
    for name, _ in uncommented:
        monkeypatch.delenv(name, raising=False)
    defaults = Settings.from_env()

    skip = {  # secrets, a path and compose-only knobs have no service default
        "SEARCH_SERVICE_READ_TOKEN",
        "SEARCH_SERVICE_WRITE_TOKEN",
        "SEARCH_SERVICE_TOKEN",
        "SEARCH_SERVICE_DB_PATH",
        "SEARCH_SERVICE_IMAGE",
        "SEARCH_SERVICE_CPUS",
        "SEARCH_SERVICE_MEMORY_LIMIT",
        "SEARCH_SERVICE_DEBUG_PORT",
        "SEARCH_SERVICE_BUILD_CONTEXT",
        "SEARCH_BACKEND_INTERNAL",
    }
    for name, value in uncommented:
        if name not in skip:
            monkeypatch.setenv(name, value)

    assert Settings.from_env() == defaults


@pytest.mark.parametrize("name", ["docker-compose.yml", "docker-compose.debug.yml"])
def test_the_compose_files_hold_no_literal_secrets(name: str) -> None:
    text = (ROOT / name).read_text("utf-8")

    assert not re.search(r"TOKEN:\s*[A-Za-z0-9]", text)  # always ${...}
    assert ".env" not in [
        line.strip() for line in text.splitlines() if "env_file" in line
    ]


def test_the_env_file_is_ignored_by_git_but_the_example_is_not() -> None:
    ignored = (ROOT / ".gitignore").read_text("utf-8").splitlines()

    assert ".env" in ignored
    assert ".env.example" not in ignored


# -- tracing ------------------------------------------------------------


TRACING = yaml.safe_load((ROOT / "docker-compose.tracing.yml").read_text("utf-8"))
OTEL_PASSED = {
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_SERVICE_NAME",
    "OTEL_TRACES_SAMPLER",
    "OTEL_TRACES_SAMPLER_ARG",
}


def test_tracing_is_off_in_the_base_file_and_documented() -> None:
    environment = SERVICE["environment"]

    assert OTEL_PASSED <= set(environment)
    for name in OTEL_PASSED:
        assert environment[name] == f"${{{name}:-}}"  # blank means off
    assert OTEL_PASSED <= documented_env_names()
    assert "JAEGER_UI_PORT" in documented_env_names()


def test_the_tracing_override_adds_jaeger_and_points_the_service_at_it() -> None:
    service = TRACING["services"]["search-service"]
    jaeger = TRACING["services"]["jaeger"]

    endpoint = service["environment"]["OTEL_EXPORTER_OTLP_ENDPOINT"]
    assert endpoint == "${OTEL_EXPORTER_OTLP_ENDPOINT:-http://jaeger:4318}"
    assert "jaeger" in service["depends_on"]
    assert jaeger["networks"] == ["backend", "tracing"]
    assert jaeger["cap_drop"] == ["ALL"]
    assert "internal" not in TRACING["networks"]["tracing"]


def test_the_jaeger_ui_is_published_on_loopback_only() -> None:
    (port,) = TRACING["services"]["jaeger"]["ports"]

    assert port.startswith("127.0.0.1:")
    assert port.endswith(":16686")
    assert not any(
        "4317" in p or "4318" in p for p in TRACING["services"]["jaeger"]["ports"]
    )
