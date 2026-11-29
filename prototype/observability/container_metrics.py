"""Export CPU and memory for this Compose project's OCR and Search containers."""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

DOCKER_API = "http://docker-socket-proxy:2375"
PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "paperless-lab9")
SERVICES = {"ocr-service", "search-service"}
PREFIX = "lab9_container_"


def docker_read(path: str, **query):
    with urlopen(f"{DOCKER_API}{path}?{urlencode(query)}", timeout=2) as response:
        return json.load(response)


def collect() -> str:
    lines = [
        f"# TYPE {PREFIX}cpu_usage_seconds_total counter",
        f"# TYPE {PREFIX}memory_working_set_bytes gauge",
    ]
    containers = docker_read(
        "/containers/json",
        filters=json.dumps({"label": [f"com.docker.compose.project={PROJECT}"]}),
    )
    for container in containers:
        service = container["Labels"].get("com.docker.compose.service")
        if service not in SERVICES:
            continue
        identifier = container["Id"]
        try:
            stats = docker_read(
                f"/containers/{identifier}/stats",
                stream="false",
                **{"one-shot": "true"},
            )
        except HTTPError as error:
            if error.code == 404:
                continue  # The container disappeared during the scrape.
            raise

        cpu = stats["cpu_stats"]["cpu_usage"].get("total_usage")
        memory = stats["memory_stats"]
        scope = f'compose_project="{PROJECT}",service="{service}"'
        labels = f'{{{scope},container_id="{identifier}"}}'
        if cpu is not None:
            lines.append(f"{PREFIX}cpu_usage_seconds_total{labels} {cpu / 1e9}")
        if "usage" in memory:
            cache = memory.get("stats", {})
            inactive = cache.get("total_inactive_file", cache.get("inactive_file", 0))
            usage = memory["usage"]
            working_set = usage - inactive if 0 <= inactive < usage else usage
            lines.append(f"{PREFIX}memory_working_set_bytes{labels} {working_set}")
    return "\n".join(lines) + "\n"


class MetricsHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path != "/metrics":
            self.send_error(404)
            return
        try:
            body = collect().encode()
        except (OSError, ValueError, KeyError) as error:
            self.log_error("Docker stats unavailable: %s", error)
            self.send_error(503, "Docker stats unavailable")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_request(self, code="-", size="-") -> None:
        if code != 200:
            super().log_request(code, size)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 9100), MetricsHandler).serve_forever()
