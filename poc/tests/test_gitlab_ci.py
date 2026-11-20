"""Regras do GitLab que o pipeline precisa respeitar (Issue 12).

O GitLab só recusa estas configurações no servidor — nem o JSON Schema oficial
do `.gitlab-ci.yml` as acusa —, então um pipeline "válido" localmente já falhou
duas vezes ao ser enviado. Os testes abaixo fixam as regras que mordem:

* `image` no topo **e** em `default:` é recusado ("is defined in top-level and
  `default:` entry");
* `cache:key:files` aceita no máximo 2 arquivos;
* nomes reservados não podem ser nome de job;
* todo job usa uma etapa declarada, e `extends`/`needs` apontam para jobs reais.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

PIPELINE = Path(__file__).resolve().parents[2] / ".gitlab-ci.yml"

# Palavras-chave globais: não são jobs e não podem ser usadas como nome de job.
GLOBAL_KEYWORDS = {
    "image",
    "services",
    "stages",
    "types",
    "before_script",
    "after_script",
    "variables",
    "cache",
    "include",
    "default",
    "workflow",
}


def load(text: str | None = None) -> dict:
    return yaml.safe_load(text if text is not None else PIPELINE.read_text("utf-8"))


def jobs(config: dict) -> dict[str, dict]:
    return {
        name: body
        for name, body in config.items()
        if name not in GLOBAL_KEYWORDS and isinstance(body, dict)
    }


def violations(config: dict) -> list[str]:
    """Lista de regras do GitLab violadas por ``config`` (vazia = ok)."""
    found: list[str] = []
    if "image" in config and "image" in (config.get("default") or {}):
        found.append("image definido no topo e em default:")
    stages = config.get("stages") or ["build", "test", "deploy"]
    for name, job in jobs(config).items():
        if name.startswith("."):
            continue
        if job.get("stage", "test") not in stages:
            found.append(f"{name}: etapa {job['stage']!r} não declarada em stages")
        key = (job.get("cache") or {}).get("key")
        files = key.get("files") if isinstance(key, dict) else None
        if files is not None and len(files) > 2:
            found.append(f"{name}: cache:key:files com {len(files)} arquivos (máx. 2)")
        for parent in _as_list(job.get("extends")):
            if parent not in config:
                found.append(f"{name}: extends de {parent!r}, que não existe")
        for need in job.get("needs") or []:
            target = need if isinstance(need, str) else need.get("job")
            if target not in jobs(config):
                found.append(f"{name}: needs de {target!r}, que não existe")
        if not any(k in job for k in ("script", "trigger", "extends")):
            found.append(f"{name}: sem script")
    return found


def _as_list(value: object) -> list[str]:
    if value is None:
        return []
    return [value] if isinstance(value, str) else list(value)  # type: ignore[arg-type]


def test_the_pipeline_respects_the_gitlab_server_side_rules() -> None:
    assert violations(load()) == []


def test_every_job_has_an_explicit_known_stage_and_a_script() -> None:
    config = load()

    assert config["stages"]
    for name, job in jobs(config).items():
        assert job["stage"] in config["stages"], name
        assert job["script"], name


def test_no_job_is_named_like_a_reserved_keyword() -> None:
    config = load()

    for name in jobs(config):
        assert name not in GLOBAL_KEYWORDS, name


# -- o guarda realmente pega os erros que o GitLab já recusou ------------------------


@pytest.mark.parametrize(
    ("snippet", "expected"),
    [
        (
            "image: python:3.12\ndefault:\n  image: python:3.12\njob:\n  script: [a]\n",
            "image definido no topo e em default:",
        ),
        (
            "job:\n  script: [a]\n  cache:\n    key:\n      files: [a, b, c]\n",
            "cache:key:files com 3 arquivos",
        ),
        ("stages: [a]\njob:\n  stage: b\n  script: [x]\n", "não declarada em stages"),
        ("job:\n  extends: .nope\n", "extends de '.nope'"),
        ("job:\n  needs: [other]\n  script: [x]\n", "needs de 'other'"),
        ("job:\n  image: python\n", "sem script"),
    ],
)
def test_the_guard_catches_known_gitlab_rejections(snippet: str, expected: str) -> None:
    assert any(expected in item for item in violations(load(snippet))), snippet


def test_a_global_keyword_is_not_mistaken_for_a_job() -> None:
    config = load("image: python:3.12\nstages: [test]\njob:\n  script: [a]\n")

    assert set(jobs(config)) == {"job"}
    assert violations(config) == []
