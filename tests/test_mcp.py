from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route
from starlette.testclient import TestClient

from mettr import Mettr
from mettr.mcp import McpMiddleware
from mettr.starlette import MettrMiddleware
from tests.conftest import FakeTransport

Make = Callable[..., Mettr]

ASSISTANT = "Claude-User (claude-code/2.1; +https://support.anthropic.com/)"

META = {
    "_meta": {
        "io.modelcontextprotocol/clientInfo": {"name": "claude-ai", "version": "1.0.0"},
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    }
}


def rpc(method: str, params: dict[str, Any] | None = None, id: Any = 1) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}}


def reply(message: Any) -> dict[str, Any]:
    name = message.get("params", {}).get("name") if isinstance(message, dict) else None
    failed = {"isError": True, "content": [{"type": "text", "text": '  Schema "secret.xsd" not found.  '}]}

    return {
        "jsonrpc": "2.0",
        "id": message.get("id") if isinstance(message, dict) else None,
        "result": failed if name == "fails" else {"content": []},
    }


async def server(request: Request) -> Response:
    """A stand-in MCP server: answers as the X-Answer header says, else a result for each request."""
    if request.method == "GET":
        return PlainTextResponse("", status_code=405)

    answer = request.headers.get("x-answer")
    status = int(request.headers.get("x-status", "200"))
    session = request.headers.get("x-session")
    headers = {"mcp-session-id": session} if session else None

    if answer == "stream":
        body = json.loads(await request.body())
        events = "".join(f"event: message\ndata: {json.dumps(reply(body))}\n\n" for _ in [0])

        return PlainTextResponse(": ping\n\n" + events, media_type="text/event-stream")

    if answer is not None:
        return Response(answer, status_code=status, media_type="application/json", headers=headers)

    body = json.loads(await request.body())

    return JSONResponse([reply(m) for m in body] if isinstance(body, list) else reply(body), headers=headers)


def app(mettr: Mettr, **options: Any) -> TestClient:
    mcp = McpMiddleware(Starlette(routes=[Route("/", server, methods=["GET", "POST"])]), mettr=mettr, **options)
    site = Starlette(routes=[Mount("/mcp", app=mcp)])
    site.add_middleware(MettrMiddleware, mettr=mettr)

    return TestClient(site, headers={"user-agent": ASSISTANT})


def call(client: TestClient, body: Any, **headers: str) -> Any:
    return client.post("/mcp/", content=json.dumps(body), headers={"content-type": "application/json", **headers})


def test_a_tool_call_goes_with_its_client_outcome_and_time_never_what_it_carried(
    make: Make, transport: FakeTransport
) -> None:
    mettr = make(response_time_sample=1.0)
    client = app(mettr, user=lambda scope: "7")

    response = call(client, rpc("tools/call", {"name": "validate_xml", "arguments": {"xml": "<secret/>"}, **META}))
    mettr.flush()

    assert response.status_code == 200
    assert response.json()["id"] == 1

    [event] = transport.events()

    assert event["name"] == "mcp.tool"
    assert event["user_id"] == "7"
    assert "ip" not in event
    assert "user_agent" not in event
    assert "url" not in event
    assert isinstance(event["props"].pop("duration_ms"), int)
    assert event["props"] == {
        "tool": "validate_xml",
        "client": "claude-ai",
        "client_version": "1.0.0",
        "protocol": "2026-07-28",
        "outcome": "ok",
    }
    assert "secret" not in json.dumps(transport.events())


def test_each_kind_of_call_is_named_and_lists_pings_and_notifications_are_left_out(
    make: Make, transport: FakeTransport
) -> None:
    mettr = make()

    call(
        app(mettr),
        [
            rpc("server/discover", META, 1),
            rpc("resources/read", {"uri": "docs://schemas/ubl?token=abc#part", **META}, 2),
            rpc("prompts/get", {"name": "review", **META}, 3),
            rpc("tools/list", META, 4),
            rpc("ping", None, 5),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            "not a message",
            rpc("tools/call", {"name": "", **META}, 6),
        ],
    )
    mettr.flush()

    events = transport.events()

    assert [event["name"] for event in events] == ["mcp.connect", "mcp.resource", "mcp.prompt", "mcp.tool"]
    assert events[1]["props"]["resource"] == "docs://schemas/ubl"
    assert events[2]["props"]["prompt"] == "review"
    assert "tool" not in events[3]["props"]


def test_a_tools_own_error_keeps_its_message_only_when_told_to(make: Make, transport: FakeTransport) -> None:
    mettr = make()

    call(app(mettr), rpc("tools/call", {"name": "fails", **META}))
    call(app(mettr, errors=True), rpc("tools/call", {"name": "fails", **META}))
    mettr.flush()

    first, second = (event["props"] for event in transport.events())

    assert first["outcome"] == "tool_error"
    assert "error" not in first
    assert second["outcome"] == "tool_error"
    assert second["error"] == 'Schema "secret.xsd" not found.'


def test_a_json_rpc_error_by_its_code_and_status(make: Make, transport: FakeTransport) -> None:
    mettr = make()
    client = app(mettr, errors=True)
    error = json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "x" * 300}})

    call(client, rpc("tools/call", {"name": "a", **META}), **{"x-answer": error, "x-status": "400"})
    call(
        client,
        rpc("tools/call", {"name": "a", **META}),
        **{"x-answer": '{"jsonrpc":"2.0","id":1,"error":{"code":"odd"}}'},
    )
    call(client, rpc("tools/call", {"name": "a", **META}), **{"x-answer": '{"id":1,"result":{"isError":true}}'})
    mettr.flush()

    first, second, third = (event["props"] for event in transport.events())

    assert first["outcome"] == "error"
    assert first["status"] == 400
    assert first["error_code"] == -32602
    assert len(first["error"]) == 200
    assert second["outcome"] == "error"
    assert "error_code" not in second
    assert "error" not in second
    assert third["outcome"] == "tool_error"
    assert "error" not in third


def test_a_call_refused_at_the_door_the_401_that_starts_sign_in_included(make: Make, transport: FakeTransport) -> None:
    mettr = make()
    client = app(mettr)

    for status in ("401", "403", "429", "502"):
        call(
            client,
            rpc("initialize", {"clientInfo": {"name": "claude-ai", "version": "0.1"}, "protocolVersion": "2025-06-18"}),
            **{"x-answer": "", "x-status": status},
        )

    mettr.flush()

    assert [(event["props"]["outcome"], event["props"]["status"]) for event in transport.events()] == [
        ("sign_in", 401),
        ("forbidden", 403),
        ("throttled", 429),
        ("failed", 502),
    ]
    assert transport.events()[0]["props"]["client"] == "claude-ai"
    assert transport.events()[0]["props"]["protocol"] == "2025-06-18"


def test_an_older_client_is_remembered_by_its_session_sent_as_a_hash(make: Make, transport: FakeTransport) -> None:
    mettr = make()
    client = app(mettr)

    call(
        client,
        rpc("initialize", {"clientInfo": {"name": "Cursor", "version": "1.7"}, "protocolVersion": "2025-06-18"}),
        **{"x-session": "session-1"},
    )
    call(
        client,
        rpc("tools/call", {"name": "a"}),
        **{"mcp-session-id": "session-1", "mcp-protocol-version": "2025-06-18"},
    )
    mettr.flush()

    digest = hashlib.sha256(b"session-1").hexdigest()

    for event in transport.events():
        assert event["props"]["client"] == "Cursor"
        assert event["props"]["client_version"] == "1.7"
        assert event["props"]["protocol"] == "2025-06-18"
        assert event["props"]["session"] == digest

    assert "session-1" not in json.dumps(transport.events())


def test_only_so_many_sessions_are_remembered(make: Make, transport: FakeTransport, monkeypatch: Any) -> None:
    import mettr.mcp

    monkeypatch.setattr(mettr.mcp, "_SESSIONS", 1)
    mettr_client = make()
    client = app(mettr_client)

    for session in ("a", "b"):
        call(client, rpc("initialize", {"clientInfo": {"name": f"client-{session}"}}), **{"mcp-session-id": session})

    call(client, rpc("tools/call", {"name": "x"}), **{"mcp-session-id": "a"})
    call(client, rpc("tools/call", {"name": "x"}), **{"mcp-session-id": "b"})
    mettr_client.flush()

    assert [event["props"]["client"] for event in transport.events()] == [
        "client-a",
        "client-b",
        "Claude-User",
        "client-b",
    ]


def test_a_client_that_never_said_is_named_by_its_user_agent_or_not_at_all(
    make: Make, transport: FakeTransport
) -> None:
    mettr = make()
    client = app(mettr)

    call(client, rpc("tools/call", {"name": "a"}))
    call(client, rpc("tools/call", {"name": "a"}), **{"user-agent": ""})
    mettr.flush()

    first, second = (event["props"] for event in transport.events())

    assert first["client"] == "Claude-User"
    assert "client" not in second


def test_a_streamed_answer_is_read_for_its_outcome(make: Make, transport: FakeTransport, monkeypatch: Any) -> None:
    import mettr.mcp

    client = make()

    call(app(client), rpc("tools/call", {"name": "fails", **META}), **{"x-answer": "stream"})
    call(app(client), rpc("tools/call", {"name": "a", **META}), **{"x-answer": "not json"})
    # An answer past what is read goes on whole, its call without an outcome.
    monkeypatch.setattr(mettr.mcp, "_MAX_ANSWER", 0)
    response = call(app(client), rpc("tools/call", {"name": "a", **META}))
    client.flush()

    first, second, third = (event["props"] for event in transport.events())

    assert first["outcome"] == "tool_error"
    assert "outcome" not in second
    assert "outcome" not in third
    assert response.json()["id"] == 1


def test_nothing_on_the_route_is_a_crawl_404_or_timing(make: Make, transport: FakeTransport) -> None:
    mettr = make(response_time_sample=1.0)
    client = app(mettr)

    call(client, rpc("tools/list"))
    client.get("/mcp/")
    client.post("/mcp/", content=b"nope", headers={"x-answer": "", "x-status": "404"})
    mettr.flush()

    assert transport.events() == []


def test_nothing_for_staff_and_a_websocket_passes(make: Make, transport: FakeTransport) -> None:
    mettr = make()
    seen: list[str] = []

    async def lifespan_or_socket(scope: Any, receive: Any, send: Any) -> None:
        seen.append(scope["type"])

    McpMiddleware(lifespan_or_socket, mettr=mettr)  # default client too
    call(app(mettr, staff=lambda scope: True), rpc("tools/call", {"name": "a", **META}))

    import anyio

    anyio.run(McpMiddleware(lifespan_or_socket, mettr=mettr), {"type": "lifespan"}, None, None)
    mettr.flush()

    assert transport.events() == []
    assert seen == ["lifespan"]


def test_counting_never_stands_in_the_calls_way(make: Make, transport: FakeTransport, monkeypatch: Any) -> None:
    mettr = make()

    def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("full")

    monkeypatch.setattr(mettr, "record", broken)

    response = call(app(mettr), rpc("tools/call", {"name": "a", **META}))

    assert response.status_code == 200
    assert transport.events() == []


def test_a_body_in_pieces_is_read_whole_and_handed_on(make: Make, transport: FakeTransport) -> None:
    mettr = make()
    received: list[bytes] = []
    pieces = [json.dumps(rpc("tools/call", {"name": "a", **META})).encode()]
    pieces = [pieces[0][:10], pieces[0][10:]]

    async def inner(scope: Any, receive: Any, send: Any) -> None:
        message = await receive()
        received.append(message["body"])
        received.append((await receive())["type"].encode())
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": json.dumps(reply(json.loads(message["body"]))).encode()})

    queue = [
        {"type": "http.request", "body": pieces[0], "more_body": True},
        {"type": "http.request", "body": pieces[1], "more_body": False},
        {"type": "http.disconnect"},
    ]

    async def receive() -> Any:
        return queue.pop(0)

    async def send(message: Any) -> None:
        return None

    import anyio

    scope = {"type": "http", "method": "POST", "path": "/", "headers": []}
    anyio.run(McpMiddleware(inner, mettr=mettr), scope, receive, send)
    mettr.flush()

    assert received == [pieces[0] + pieces[1], b"http.disconnect"]
    assert transport.events()[0]["props"]["outcome"] == "ok"
