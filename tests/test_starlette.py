from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route, WebSocketRoute
from starlette.testclient import TestClient
from starlette.websockets import WebSocket

from mettr import Mettr
from mettr.starlette import MettrMiddleware, _read, visitor
from tests.conftest import FakeTransport, untimed

Make = Callable[..., Mettr]


def fastapi(mettr: Mettr, **options: Any) -> FastAPI:
    app = FastAPI()

    @app.get("/posts/{pk}")
    def post(pk: int, request: Request) -> str:
        if pk == 7:
            request.state.mettr_user_id = 7

        return "post"

    @app.get("/boom")
    def boom() -> str:
        raise KeyError("secret")

    @app.get("/teapot")
    def teapot() -> str:
        raise HTTPException(status_code=418)

    app.add_middleware(MettrMiddleware, mettr=mettr, **options)

    return app


def test_sends_404s_crawls_exceptions_and_timings_by_route(make: Make, transport: FakeTransport) -> None:
    mettr = make(random=lambda: 0.0)
    client = TestClient(fastapi(mettr), raise_server_exceptions=False)

    client.get("/nope?x=1", headers={"user-agent": "Mozilla/5.0", "referer": "http://testserver/docs"})
    client.get("/posts/1", headers={"user-agent": "OAI-SearchBot/1.0 (+https://openai.com/searchbot)"})
    client.get("/posts/7")
    client.get("/teapot")
    client.get("/boom")
    mettr.flush()

    events = untimed(transport.events())

    assert [(event["type"], event.get("name"), event.get("props"), event.get("user_id")) for event in events] == [
        ("error", "404", None, None),
        ("event", "response_time", {"ms": 0, "route": "(none)", "status": 404}, None),
        ("crawl", None, {"status": 200}, None),
        ("event", "response_time", {"ms": 0, "route": "/posts/{pk}", "status": 200}, None),
        ("event", "response_time", {"ms": 0, "route": "/posts/{pk}", "status": 200}, "7"),
        ("event", "response_time", {"ms": 0, "route": "/teapot", "status": 418}, None),
        ("error", "exception", {"class": "KeyError"}, None),
        ("event", "response_time", {"ms": 0, "route": "/boom", "status": 500}, None),
    ]
    assert transport.events()[0]["url"] == "http://testserver/nope?x=1"
    # The 404 goes with the page the visitor came from; its timing does not.
    assert transport.events()[0]["referrer"] == "http://testserver/docs"
    assert "referrer" not in transport.events()[1]


def test_serves_the_proxy(make: Make, transport: FakeTransport) -> None:
    mettr = make()
    client = TestClient(fastapi(mettr, staff=lambda request: False))

    script = client.get("/_live/script.js")
    assert (script.status_code, script.text, script.headers["cache-control"]) == (
        200,
        "/* s */",
        "public, max-age=3600",
    )

    posted = client.post(
        "/_live/events", content=json.dumps({"key": "pk_test", "type": "pageview", "url": "https://example.com/"})
    )
    assert (posted.status_code, posted.json()) == (202, {"accepted": 1})

    large = client.post("/_live/events", content=b"a" * 70_000)
    assert large.status_code == 413

    mettr.flush()
    assert transport.events() == [
        {"type": "pageview", "url": "https://example.com/", "ip": "testclient", "user_agent": "testclient"}
    ]


def test_leaves_the_proxy_path_to_the_app_without_one(make: Make) -> None:
    client = TestClient(fastapi(make(proxy_path=None)))

    assert client.get("/_live/script.js").status_code == 404


def test_reads_starlettes_user_and_lets_websockets_through(make: Make, transport: FakeTransport) -> None:
    class User:
        is_authenticated = True
        identity = "ada"

    async def page(request: Request) -> PlainTextResponse:
        return PlainTextResponse("ok", status_code=404)

    async def socket(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.close()

    async def with_user(scope: Any, receive: Any, send: Any) -> None:
        scope["user"] = User()
        await inner(scope, receive, send)

    mettr = make()
    inner = MettrMiddleware(Starlette(routes=[Route("/", page), WebSocketRoute("/ws", socket)]), mettr=mettr)
    client = TestClient(with_user)

    client.get("/")
    with client.websocket_connect("/ws"):
        pass
    mettr.flush()

    assert [event["user_id"] for event in transport.events()] == ["ada"]


def test_the_visitor_behind_a_proxy_or_without_a_client() -> None:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "query_string": b"",
        "headers": [
            (b"host", b"example.com"),
            (b"x-forwarded-for", b"104.16.0.1"),
            (b"cf-connecting-ip", b"198.51.100.9"),
        ],
        "client": ("10.0.0.1", 1234),
    }

    assert visitor(Request(scope)).ip == "10.0.0.1"
    assert visitor(Request(scope), trust_forwarded=True).ip == "198.51.100.9"
    assert visitor(Request({**scope, "client": None})).ip is None
    assert visitor(Request({**scope, "user": object()})).user_id is None


def test_reads_a_body_in_parts_and_no_further_than_past_the_cap() -> None:
    import asyncio

    def receiving(*parts: tuple[bytes, bool]) -> Any:
        messages = iter([{"type": "http.request", "body": body, "more_body": more} for body, more in parts])

        async def receive() -> dict[str, Any]:
            return next(messages)

        return receive

    assert asyncio.run(_read(receiving((b'{"a":', True), (b"1}", False)))) == b'{"a":1}'
    # Past the cap the rest is never asked for.
    assert len(asyncio.run(_read(receiving((b"a" * 70_000, True))))) == 70_000


def test_takes_the_environments_client_by_default(monkeypatch: Any) -> None:
    monkeypatch.setenv("METTR_SECRET_KEY", "sk_env")

    assert MettrMiddleware(Starlette()).mettr.secret_key == "sk_env"
