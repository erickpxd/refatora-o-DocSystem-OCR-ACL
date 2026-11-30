"""Playwright smoke of the real Paperless UI, OCR worker and Search ACL."""

import io
import json
import os
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

# The default prototype and service suites can run without browser dependencies.
playwright = pytest.importorskip("playwright.sync_api")
Image = pytest.importorskip("PIL.Image")
ImageDraw = pytest.importorskip("PIL.ImageDraw")
ImageFont = pytest.importorskip("PIL.ImageFont")

BASE = os.getenv("E2E_PAPERLESS_URL")
OCR_TEXT = "PAPERLESS LABORATORY"

pytestmark = pytest.mark.skipif(
    not BASE, reason="Run make browser-e2e for an isolated stack"
)


class Evidence:
    def __init__(self, folder):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.records = []
        self.result = {}

    def log(self, stage, started, *, status, **fields):
        record = {
            "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "correlation_id": self.result["correlation_id"],
            "stage": stage,
            "status": status,
            "duration_ms": round((time.monotonic() - started) * 1000, 2),
            **fields,
        }
        self.records.append(record)
        print(json.dumps(record), flush=True)

    def export(self, failed):
        (self.folder / "browser-events.jsonl").write_text(
            "".join(json.dumps(record) + "\n" for record in self.records),
            encoding="utf-8",
        )
        self.result["passed"] = not failed
        self.result["errors"] = int(failed)
        self.result["steps"] = self.records
        (self.folder / "browser-metrics.json").write_text(
            json.dumps(self.result, indent=2) + "\n",
            encoding="utf-8",
        )


def synthetic_image():
    image = Image.new("RGB", (1400, 500), "white")
    font = ImageFont.load_default(size=82)
    ImageDraw.Draw(image).text((85, 190), OCR_TEXT, font=font, fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def await_ocr(request, title):
    deadline = time.monotonic() + 75
    while time.monotonic() < deadline:
        response = request.get(
            "/api/documents/",
            params={"title__icontains": title, "page_size": 10},
            timeout=5000,
        )
        assert response.ok, f"Document API returned HTTP {response.status}"
        for document in response.json()["results"]:
            if (
                document["title"] == title
                and OCR_TEXT in document.get("content", "").upper()
            ):
                return document
        time.sleep(1)
    raise AssertionError(
        "The uploaded document and its expected OCR text did not become available"
    )


def search_matches(response, marker):
    url = urlsplit(response.url)
    return url.path == "/api/search/" and parse_qs(url.query).get("query") == [marker]


def test_upload_ocr_and_search_in_browser():
    evidence = Evidence(Path(os.getenv("E2E_ARTIFACTS", "/artifacts")))
    key = uuid4().hex[:10]
    title = f"e2e-paperless-{key}"
    marker = f"searchonly{key}"
    evidence.result["case"] = "upload_ocr_search_browser"
    evidence.result["correlation_id"] = key
    stage = "browser_start"
    started = time.monotonic()
    failed = True
    with playwright.sync_playwright() as pw:
        browser = None
        page = None
        try:
            browser = pw.chromium.launch()
            page = browser.new_page(
                base_url=BASE,
                viewport={"width": 1400, "height": 940},
                locale="en-US",
            )
            stage = "login"
            started = time.monotonic()
            page.goto("/accounts/login/")
            page.locator("#inputUsername").fill(os.environ["E2E_USER"])
            page.locator("#inputPassword").fill(os.environ["E2E_PASSWORD"])
            page.locator("form").filter(has=page.locator("#inputUsername")).locator(
                "button[type=submit]"
            ).click()
            upload = page.locator("pngx-upload-file-widget input[type=file]")
            upload.wait_for(state="attached", timeout=25000)
            evidence.log(stage, started, status="passed")

            stage = "upload"
            started = time.monotonic()
            with page.expect_response(
                lambda response: (
                    urlsplit(response.url).path == "/api/documents/post_document/"
                    and response.request.method == "POST"
                )
            ) as posted:
                upload.set_input_files(
                    {
                        "name": title + ".png",
                        "mimeType": "image/png",
                        "buffer": synthetic_image(),
                    }
                )
            response = posted.value
            assert response.ok, f"Upload returned HTTP {response.status}"
            task_id = str(response.json())
            evidence.result["task_id"] = task_id
            evidence.log(
                stage,
                started,
                status="passed",
                http_status=response.status,
                task_id=task_id,
            )

            stage = "ocr"
            started = time.monotonic()
            document = await_ocr(page.request, title)
            document_id = document["id"]
            evidence.result["document_id"] = document_id
            evidence.log(
                stage,
                started,
                status="passed",
                document_id=document_id,
                task_id=task_id,
            )

            stage = "seed_search_projection"
            started = time.monotonic()
            search = pw.request.new_context(
                base_url=os.environ["E2E_SEARCH_URL"],
                extra_http_headers={
                    "Authorization": "Bearer " + os.environ["E2E_SEARCH_WRITE_TOKEN"]
                },
            )
            try:
                # This unique term exists only in Search, so the legacy index
                # cannot satisfy the subsequent browser assertion.
                assert marker not in document["content"]
                response = search.post(
                    "/api/v1/search/index",
                    data={
                        "document_id": str(document_id),
                        "title": title,
                        "content": f"{document['content']} {marker}",
                    },
                )
                assert response.ok, f"Indexing returned HTTP {response.status}"
                evidence.log(
                    stage, started, status="passed", http_status=response.status
                )
            finally:
                search.dispose()

            stage = "search_ui"
            started = time.monotonic()
            with page.expect_response(
                lambda response: search_matches(response, marker)
            ) as queried:
                page.locator('pngx-global-search input[name="query"]').fill(marker)
            response = queried.value
            assert response.ok, f"Search returned HTTP {response.status}"
            assert [record["id"] for record in response.json()["documents"]] == [
                document_id
            ]
            result = page.locator("pngx-global-search .dropdown-item").filter(
                has_text=title
            )
            playwright.expect(result).to_be_visible(timeout=10000)
            evidence.log(
                stage,
                started,
                status="passed",
                http_status=response.status,
                document_id=document_id,
            )

            page.screenshot(
                path=evidence.folder / "browser-search.png",
                scale="css",
                style="ngb-toast { visibility: hidden !important; }",
            )

            stage = "open_document"
            started = time.monotonic()
            result.click()
            playwright.expect(page).to_have_url(
                re.compile(rf"/documents/{document_id}(?:[/?#]|$)")
            )
            evidence.log(stage, started, status="passed", document_id=document_id)
            failed = False
        except Exception as exc:
            evidence.log(stage, started, status="failed", error=type(exc).__name__)
            if page is not None and stage not in {"browser_start", "login"}:
                page.screenshot(
                    path=evidence.folder / "browser-failure.png", scale="css"
                )
            raise
        finally:
            evidence.export(failed)
            if browser is not None:
                browser.close()
