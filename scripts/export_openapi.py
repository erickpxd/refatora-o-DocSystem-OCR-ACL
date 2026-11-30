"""Write (or verify) ``openapi.yaml`` from the FastAPI application.

The application is the single source of truth for the API contract: routes,
Pydantic models and their constraints define ``/openapi.json``, and
``openapi.yaml`` is that same document rendered for people and tools that
prefer a file. Never edit the YAML by hand.

    PYTHONPATH=src python scripts/export_openapi.py          # regenerate
    PYTHONPATH=src python scripts/export_openapi.py --check  # fail if stale

``make openapi`` and ``make openapi-check`` wrap the two modes; the test suite
(``tests/test_openapi_contract.py``) also fails when the file is stale.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

SPEC_PATH = Path(__file__).resolve().parent.parent / "openapi.yaml"
HEADER = (
    "# Generated from the FastAPI application by scripts/export_openapi.py.\n"
    "# Do not edit by hand: change the routes or models, then run `make openapi`.\n"
)


class _LiteralDumper(yaml.SafeDumper):
    """Keeps multi-line descriptions readable as ``|`` blocks."""


def _represent_str(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    style = "|" if "\n" in data else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_LiteralDumper.add_representer(str, _represent_str)


def build_spec() -> dict[str, Any]:
    """The application's OpenAPI document as plain JSON-compatible data."""
    # Importing the app opens its SQLite file; point it at a throwaway path so
    # exporting never touches a real index.
    with tempfile.TemporaryDirectory() as scratch:
        os.environ["SEARCH_SERVICE_DB_PATH"] = str(Path(scratch) / "export.db")
        from search_service.main import app

        spec: dict[str, Any] = json.loads(json.dumps(app.openapi()))
    return spec


def render(spec: dict[str, Any]) -> str:
    text = HEADER + yaml.dump(
        spec,
        Dumper=_LiteralDumper,
        sort_keys=False,
        allow_unicode=True,
        width=88,
    )
    if yaml.safe_load(text) != spec:
        raise RuntimeError("the rendered YAML does not round-trip to the spec")
    return text


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 1 instead of writing when openapi.yaml is out of date",
    )
    arguments = parser.parse_args()

    rendered = render(build_spec())
    current = SPEC_PATH.read_text(encoding="utf-8") if SPEC_PATH.exists() else ""
    if arguments.check:
        if current != rendered:
            print(
                "openapi.yaml is out of date with the application; "
                "run `make openapi` and commit the result.",
                file=sys.stderr,
            )
            return 1
        print("openapi.yaml is up to date")
        return 0
    SPEC_PATH.write_text(rendered, encoding="utf-8")
    print(f"wrote {SPEC_PATH.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
