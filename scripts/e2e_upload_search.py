#!/usr/bin/env python3
"""Cenário ponta a ponta: upload -> OCR -> persistência -> busca (Issue 11).

Três usos, todos só com a biblioteca padrão (Pillow só para desenhar o PNG,
e só dentro do contêiner do Paperless, que já o traz):

``run``          roda DENTRO do webserver (``scripts/test-e2e-upload-search.sh``
                 o envia por stdin) e imprime um JSON com cada etapa;
``verify-logs``  confere, nos logs do webserver, que o OCR e a busca seguiram o
                 caminho esperado para a tarefa do upload (legado ou serviço);
``report``       junta os resultados dos modos em ``summary.json`` e
                 ``junit.xml`` e sai com código 1 se algum modo falhou.

As flags vêm do ambiente do contêiner (``OCR_ACL_ENABLED`` e
``SEARCH_ACL_ENABLED``), então o mesmo código serve ao modo legado e ao
modernizado.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

# Letras com formas distintas na fonte monoespaçada da imagem de teste.
# O marcador é um único token ASCII que a ACL encaminha ao Search Service.
MARKER_ALPHABET = "BDHKMNWX"
MARKER_PREFIX = "ZEE"


def make_marker(length: int = 8) -> str:
    return MARKER_PREFIX + "".join(
        secrets.choice(MARKER_ALPHABET) for _ in range(length)
    )


def render_png(marker: str) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1600, 650), "white")
    draw = ImageDraw.Draw(image)
    bold = ImageFont.truetype("LiberationMono-Bold.ttf", size=115)
    regular = ImageFont.truetype("LiberationSans-Regular.ttf", size=96)
    draw.text((800, 220), marker, font=bold, fill="black", anchor="mm")
    draw.text((800, 425), marker, font=regular, fill="black", anchor="mm")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def encode_multipart(filename: str, content: bytes, mime: str) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="document"; filename="{filename}"\r\n'
        f"Content-Type: {mime}\r\n\r\n"
    ).encode()
    return head + content + f"\r\n--{boundary}--\r\n".encode(), (
        f"multipart/form-data; boundary={boundary}"
    )


def content_has_marker(content: str, marker: str) -> bool:
    """O OCR pode inserir espaços e mudar a caixa; o marcador não pode mudar."""
    return marker in "".join(content.split()).upper()


def flag(name: str) -> bool:
    return os.getenv(name, "false").strip().lower() in {"1", "true", "yes", "on"}


class Http:
    def __init__(self, base: str, headers: dict[str, str]) -> None:
        self.base, self.headers = base, headers

    def call(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        *,
        ctype: str | None = None,
    ) -> tuple[int, Any]:
        headers = dict(self.headers)
        if ctype:
            headers["Content-Type"] = ctype
        request = urllib.request.Request(
            self.base + path, data=body, method=method, headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw, status = response.read(), response.status
        except urllib.error.HTTPError as error:
            raw, status = error.read(), error.code
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, raw.decode("utf-8", "replace")


def wait_for(check, timeout: float, interval: float = 1.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = check()
        if last:
            return last
        time.sleep(interval)
    return None


class Scenario:
    """Executa as etapas e registra cada uma; a primeira falha interrompe."""

    def __init__(self) -> None:
        self.ocr_acl = flag("OCR_ACL_ENABLED")
        self.search_acl = flag("SEARCH_ACL_ENABLED")
        self.marker = make_marker()
        self.steps: list[dict[str, Any]] = []
        self.result: dict[str, Any] = {
            "marker": self.marker,
            "ocr_acl_enabled": self.ocr_acl,
            "search_acl_enabled": self.search_acl,
        }
        auth = base64.b64encode(
            f"{os.environ['PAPERLESS_ADMIN_USER']}:{os.environ['PAPERLESS_ADMIN_PASSWORD']}".encode()
        ).decode()
        self.paperless = Http(
            "http://localhost:8000", {"Authorization": f"Basic {auth}"}
        )
        self.search = Http(
            os.getenv("SEARCH_BASE_URL", "http://search-service:8002"),
            {
                "Authorization": f"Bearer {os.environ['SEARCH_SERVICE_TOKEN']}",
                "Content-Type": "application/json",
            },
        )

    def step(self, name: str, action) -> Any:
        started = time.monotonic()
        try:
            value = action()
        except Exception as exc:
            self.steps.append(
                {
                    "step": name,
                    "status": "failed",
                    "seconds": round(time.monotonic() - started, 2),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            raise
        self.steps.append(
            {
                "step": name,
                "status": "passed",
                "seconds": round(time.monotonic() - started, 2),
            }
        )
        return value

    def find(self) -> list[int]:
        status, data = self.paperless.call(
            "GET",
            f"/api/documents/?text={urllib.parse.quote(self.marker)}&page_size=25",
        )
        if status != 200:
            raise RuntimeError(f"busca retornou HTTP {status}: {data}")
        return [item["id"] for item in data["results"]]

    def upload(self) -> str:
        body, ctype = encode_multipart(
            f"{self.marker.lower()}.png", render_png(self.marker), "image/png"
        )
        status, data = self.paperless.call(
            "POST", "/api/documents/post_document/", body, ctype=ctype
        )
        if status != 200:
            raise RuntimeError(f"upload retornou HTTP {status}: {data}")
        return str(data)

    def await_task(self, task_id: str) -> dict[str, Any]:
        def poll():
            status, data = self.paperless.call("GET", f"/api/tasks/?task_id={task_id}")
            if status != 200 or not data:
                return None
            task = (
                data[0]
                if isinstance(data, list)
                else (data.get("results") or [None])[0]
            )
            if task and str(task.get("status", "")).upper() in {"SUCCESS", "FAILURE"}:
                return task
            return None

        task = wait_for(poll, 150, 2)
        if task is None:
            raise TimeoutError(f"tarefa {task_id} não terminou em 150 s")
        if str(task["status"]).upper() != "SUCCESS":
            raise RuntimeError(
                f"tarefa terminou como {task['status']}: {task.get('result')}"
            )
        return task

    def run(self) -> dict[str, Any]:
        failed = None
        try:
            task_id = self.step("upload", self.upload)
            self.result["task_id"] = task_id
            task = self.step("celery_task_success", lambda: self.await_task(task_id))
            ids = task.get("related_document_ids") or []
            if len(ids) != 1:
                raise RuntimeError(f"esperado 1 documento relacionado, veio {ids}")
            doc_id = self.result["document_id"] = ids[0]

            def check_content():
                status, doc = self.paperless.call("GET", f"/api/documents/{doc_id}/")
                if status != 200 or not content_has_marker(
                    doc.get("content", ""), self.marker
                ):
                    excerpt = doc.get("content", "")[:200]
                    raise AssertionError(
                        f"marcador {self.marker} ausente do conteúdo: {excerpt!r}"
                    )
                self.result["content_excerpt"] = doc["content"].strip()[:80]
                return doc

            doc = self.step("content_persisted_with_marker", check_content)

            if not self.search_acl:

                def legacy_found():
                    if not wait_for(lambda: doc_id in self.find(), 30):
                        raise AssertionError(
                            "busca legada (Tantivy) não encontrou o documento"
                        )

                self.step("search_legacy_finds_document", legacy_found)
            else:

                def before():
                    if doc_id in self.find():
                        raise AssertionError(
                            "documento visível antes de indexar no serviço: a busca "
                            "não está sendo respondida pelo Search Service"
                        )

                self.step("search_routed_empty_before_projection", before)

                def project():
                    status, data = self.search.call(
                        "POST",
                        "/api/v1/search/index",
                        json.dumps(
                            {
                                "document_id": str(doc_id),
                                "title": doc["title"],
                                "content": doc["content"],
                                "tags": [],
                            }
                        ).encode(),
                    )
                    if status != 200:
                        raise RuntimeError(f"indexação retornou HTTP {status}: {data}")

                self.step("project_document_into_search_service", project)

                def routed_found():
                    if not wait_for(lambda: doc_id in self.find(), 30):
                        raise AssertionError(
                            "busca roteada não encontrou o documento projetado"
                        )

                self.step("search_routed_finds_document", routed_found)
        except Exception as exc:
            failed = f"{type(exc).__name__}: {exc}"
        self.result["steps"] = self.steps
        self.result["passed"] = failed is None
        if failed:
            self.result["error"] = failed
        return self.result


def verify_logs(result: dict[str, Any], log_text: str) -> list[str]:
    """Problemas encontrados nos logs do webserver (vazio = caminho correto)."""
    task_id = str(result.get("task_id", ""))
    events = []
    for line in log_text.splitlines():
        start = line.find("{")
        if start < 0:
            continue
        try:
            events.append(json.loads(line[start:]))
        except ValueError:
            continue
    problems = []
    ocr_done = [e for e in events if e.get("event") == "acl.ocr.succeeded"]
    mine = [e for e in ocr_done if e.get("task_id") == task_id]
    if result["ocr_acl_enabled"]:
        if not any(e.get("ocr_source") == "ocr-service" for e in mine):
            problems.append(
                f"sem acl.ocr.succeeded (ocr-service) para a tarefa {task_id}"
            )
        bad = {
            "acl.ocr.fallback_triggered",
            "acl.ocr.failed",
            "acl.ocr.fallback_failed",
        }
        if any(e.get("event") in bad for e in events):
            problems.append("a ACL de OCR falhou ou acionou o fallback legado")
    elif ocr_done:
        problems.append("modo legado, mas a ACL de OCR processou documentos")
    routed = [e for e in events if e.get("event") == "search.routing.request_routed"]
    fallbacks = [
        e for e in events if e.get("event") == "search.routing.fallback_triggered"
    ]
    if result["search_acl_enabled"]:
        if not routed:
            problems.append(
                "sem search.routing.request_routed: a busca não foi roteada"
            )
        if fallbacks:
            problems.append(f"{len(fallbacks)} fallback(s) de busca para o legado")
    elif routed or fallbacks:
        problems.append("modo legado, mas a busca foi roteada ao serviço")
    result["log_evidence"] = {
        "ocr_acl_succeeded_for_task": len(mine),
        "search_routed_events": len(routed),
        "search_fallback_events": len(fallbacks),
    }
    return problems


def build_junit(results: list[dict[str, Any]]) -> str:
    cases = [(r["mode"], s) for r in results for s in r["steps"]]
    suite = ElementTree.Element(
        "testsuite",
        name="upload-ocr-persistence-search",
        tests=str(len(cases) + len(results)),
        failures=str(
            sum(1 for _, s in cases if s["status"] == "failed")
            + sum(1 for r in results if r["log_problems"])
        ),
    )
    for mode, step in cases:
        case = ElementTree.SubElement(
            suite,
            "testcase",
            classname=mode,
            name=step["step"],
            time=str(step["seconds"]),
        )
        if step["status"] == "failed":
            ElementTree.SubElement(case, "failure", message=step["error"])
    for result in results:
        case = ElementTree.SubElement(
            suite,
            "testcase",
            classname=result["mode"],
            name="log_evidence_matches_mode",
        )
        if result["log_problems"]:
            ElementTree.SubElement(
                case, "failure", message="; ".join(result["log_problems"])
            )
    return ElementTree.tostring(suite, encoding="unicode") + "\n"


def cmd_report(directory: Path) -> int:
    results = [json.loads(p.read_text()) for p in sorted(directory.glob("mode-*.json"))]
    for r in results:
        r["passed"] = bool(r.get("passed")) and not r.get("log_problems")
    ok = bool(results) and all(r["passed"] for r in results)
    summary = {"passed": ok, "modes": results}
    (directory / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (directory / "junit.xml").write_text(build_junit(results))
    for r in results:
        print(f"{'PASS' if r['passed'] else 'FAIL'}  {r['mode']}")
        for s in r["steps"]:
            print(f"        {s['status']:6} {s['step']} ({s['seconds']}s)")
        for p in r.get("log_problems", []):
            print(f"        LOG    {p}")
        if r.get("error"):
            print(f"        ERROR  {r['error']}")
    if not results:
        print("FAIL  nenhum resultado encontrado", file=sys.stderr)
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run")
    verify = sub.add_parser("verify-logs")
    verify.add_argument("result", type=Path)
    verify.add_argument("log", type=Path)
    verify.add_argument("--mode", required=True)
    report = sub.add_parser("report")
    report.add_argument("directory", type=Path)
    args = parser.parse_args()

    if args.command == "run":
        result = Scenario().run()
        print(json.dumps(result))
        return 0 if result["passed"] else 1
    if args.command == "verify-logs":
        result = json.loads(args.result.read_text())
        result["mode"] = args.mode
        result["log_problems"] = verify_logs(
            result, args.log.read_text(errors="replace")
        )
        args.result.write_text(json.dumps(result, indent=2) + "\n")
        return 1 if result["log_problems"] else 0
    return cmd_report(args.directory)


if __name__ == "__main__":
    raise SystemExit(main())
