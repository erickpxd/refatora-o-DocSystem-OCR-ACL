"""Streaming and declared body size limits, independent of the search routes."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi import Request
from fastapi.testclient import TestClient

from search_service.interfaces.limits import BodySizeLimitMiddleware

LIMIT = 100


def make_client(limit: int = LIMIT) -> TestClient:
    app = FastAPI()
    state = {"limit": limit}
    app.add_middleware(
        BodySizeLimitMiddleware,
        path="/limited",
        max_bytes=lambda: state["limit"],
    )

    @app.post("/limited")
    async def limited(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @app.post("/free")
    async def free(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @app.get("/limited")
    async def read_only() -> dict[str, str]:
        return {"status": "ok"}

    client = TestClient(app)
    client.state = state  # type: ignore[attr-defined]
    return client


def test_body_within_the_limit_is_passed_through() -> None:
    response = make_client().post("/limited", content=b"x" * LIMIT)

    assert response.status_code == 200
    assert response.json() == {"size": LIMIT}


def test_declared_content_length_over_the_limit_is_rejected() -> None:
    response = make_client().post("/limited", content=b"x" * (LIMIT + 1))

    assert response.status_code == 413
    body = response.json()
    assert body["code"] == "payload_too_large"
    assert str(LIMIT) in body["message"]


def test_chunked_body_is_cut_off_when_it_crosses_the_limit() -> None:
    def chunks():
        for _ in range(10):
            yield b"x" * 30  # 300 bytes in total, no Content-Length

    response = make_client().post("/limited", content=chunks())

    assert response.status_code == 413
    assert response.json()["code"] == "payload_too_large"


def test_chunked_body_within_the_limit_is_accepted() -> None:
    def chunks():
        yield b"x" * 40
        yield b"y" * 40

    response = make_client().post("/limited", content=chunks())

    assert response.status_code == 200
    assert response.json() == {"size": 80}


def test_other_paths_and_methods_are_not_limited() -> None:
    client = make_client()

    assert client.post("/free", content=b"x" * 10_000).status_code == 200
    assert client.get("/limited").status_code == 200


def test_the_limit_is_evaluated_per_request() -> None:
    client = make_client()
    assert client.post("/limited", content=b"x" * 150).status_code == 413

    client.state["limit"] = 1000  # type: ignore[attr-defined]

    assert client.post("/limited", content=b"x" * 150).status_code == 200


def test_a_chunked_body_over_the_limit_is_cut_off_and_answered_once() -> None:
    """No Content-Length: the limit is enforced while the body streams in."""
    import asyncio

    messages: list[dict] = []
    chunks = [
        {"type": "http.request", "body": b"x" * 60, "more_body": True},
        {"type": "http.request", "body": b"x" * 60, "more_body": True},
        {"type": "http.request", "body": b"x" * 60, "more_body": False},
    ]
    reads: list[dict] = []

    async def receive() -> dict:
        message = chunks.pop(0) if chunks else {"type": "http.disconnect"}
        reads.append(message)
        return message

    async def send(message: dict) -> None:
        messages.append(message)

    async def downstream(scope, receive, send) -> None:
        while True:
            message = await receive()
            if message["type"] != "http.request" or not message.get("more_body"):
                return

    middleware = BodySizeLimitMiddleware(
        downstream, path="/limited", max_bytes=lambda: LIMIT
    )
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/limited",
        "headers": [],
        "query_string": b"",
    }

    asyncio.run(middleware(scope, receive, send))

    starts = [m for m in messages if m["type"] == "http.response.start"]
    assert [m["status"] for m in starts] == [413]
