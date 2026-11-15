#!/usr/bin/env python3
"""Renderiza logs reais em HTML para captura pelo Chrome headless."""

from __future__ import annotations

import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOGS = ROOT / "logs"
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")

EVIDENCES = {
    "01-ambiente-docker": ("Ambiente Docker saudável", 38),
    "02-testes-acl": ("Testes de integração da ACL", 24),
    "03-testes-ocr": ("Testes HTTP do OCR Service", 24),
    "04-testes-search": ("Testes HTTP do Search Service", 24),
    "05-respostas-http-reais": ("Respostas HTTP reais do Paperless", 30),
    "06-validacao-pydantic": ("Validação automática com Pydantic", 42),
    "07-backfill-dry-run": ("Backfill em modo dry-run", 20),
    "08-idempotencia-manifesto": ("Idempotência e manifesto JSONL", 52),
    "09-rollback": ("Rollback controlado da projeção", 20),
    "10-validacao-compose": ("Validação do Docker Compose", 12),
    "11-git-repositorios": ("Git, branches e repositórios", 130),
}


def clean_log(path: Path, limit: int) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = ANSI.sub("", text).replace("\r", "\n")
    lines = []
    for line in text.splitlines():
        if line.startswith("Script started on") or line.startswith("Script done on"):
            continue
        if line.strip() in {"", "[?25h", "[?25l"} and lines and lines[-1] == "":
            continue
        lines.append(line.rstrip())
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines[-limit:])


for stem, (title, limit) in EVIDENCES.items():
    log_path = LOGS / f"{stem}.log"
    if not log_path.is_file():
        raise SystemExit(f"Log ausente: {log_path}")
    content = html.escape(clean_log(log_path, limit))
    document = f"""<!doctype html>
<html lang="pt-BR">
<meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 42px; background: #0b1020; color: #e6edf3;
          font-family: Inter, system-ui, sans-serif; }}
  article {{ max-width: 1510px; margin: auto; border: 1px solid #334155;
             border-radius: 16px; overflow: hidden; background: #111827; }}
  header {{ padding: 22px 28px; background: #162033; border-bottom: 1px solid #334155; }}
  h1 {{ margin: 0 0 8px; font-size: 28px; }}
  p {{ margin: 0; color: #9fb0c3; font-size: 16px; }}
  pre {{ margin: 0; padding: 28px; white-space: pre-wrap; overflow-wrap: anywhere;
         font: 17px/1.48 "DejaVu Sans Mono", monospace; color: #d6e2f0; }}
  .source {{ color: #7dd3fc; }}
</style>
<body><article><header><h1>{html.escape(title)}</h1>
<p><span class="source">Saída real:</span> logs/{stem}.log · 15/11/2026</p>
</header><pre>{content}</pre></article></body></html>"""
    (ROOT / f"{stem}.html").write_text(document, encoding="utf-8")
