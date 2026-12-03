"""
Calls to your own MCP server, for mettr's MCP panels: wrap the server's
ASGI app (FastMCP's streamable_http_app() or sse_app(), or any other)
with McpMiddleware, outside its auth, so the 401 that sends a client to
sign in is counted too:

    app = McpMiddleware(mcp.streamable_http_app(), mettr=mettr, user=lambda scope: ...)

Each call an AI assistant makes (the handshake, a tool, a resource, a
prompt) is sent as an ``mcp.*`` event with the client, how the call ended
and how long it took. What a call was about is sent (the tool's,
resource's or prompt's name), never what it carried or what came back; a
failed call's message only with errors=True (it may quote the user).
Nothing of the client's address or user agent is sent: they are the
assistant's servers', not the person's. Lists and pings are not sent.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from mettr._client import Mettr, Visitor
from mettr._contract import MCP_ERROR_LENGTH, MCP_META_CLIENT_INFO, MCP_META_PROTOCOL_VERSION, MCP_METHODS

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

_TARGETS = {"mcp.tool": "tool", "mcp.resource": "resource", "mcp.prompt": "prompt"}

#: How many older clients' sessions are remembered at once.
_SESSIONS = 10_000

#: How much of an answer is read for its outcome; the rest still goes to the client.
_MAX_ANSWER = 1_048_576


def _text(value: Any, length: int) -> str | None:
    return value[:length] if isinstance(value, str) and value != "" else None


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _key(value: Any) -> str:
    return json.dumps(value)


def _messages(raw: bytes) -> list[Any]:
    try:
        body = json.loads(raw)
    except ValueError:
        return []

    return body if isinstance(body, list) else [body]


def _answers(raw: bytes, content_type: str) -> dict[str, dict[str, Any]]:
    """The JSON-RPC answers by the id they answer, from JSON or a stream of events."""
    if content_type.startswith("text/event-stream"):
        found = [
            message
            for line in raw.decode("utf-8", "replace").splitlines()
            if line.startswith("data:")
            for message in _messages(line[5:].strip().encode())
        ]
    else:
        found = _messages(raw)

    return {_key(answer["id"]): answer for answer in found if isinstance(answer, dict) and "id" in answer}


def _outcome(status: int, answer: dict[str, Any] | None, errors: bool) -> dict[str, Any]:
    """
    How the call ended: refused at the door (sign_in, forbidden, throttled,
    failed, with the status), a JSON-RPC error, the tool's own error, or ok.
    """

    def keep(message: Any) -> dict[str, Any]:
        kept = message.strip()[:MCP_ERROR_LENGTH] if errors and isinstance(message, str) else ""

        return {"error": kept} if kept else {}

    failed = {"status": status} if status >= 400 else {}
    error = (answer or {}).get("error")

    if isinstance(error, dict):
        code = error.get("code")

        return {
            "outcome": "error",
            **failed,
            **({"error_code": code} if isinstance(code, int) else {}),
            **keep(error.get("message")),
        }

    if status >= 400:
        named = {401: "sign_in", 403: "forbidden", 429: "throttled"}

        return {"outcome": named.get(status, "failed"), **failed}

    if answer is None:
        return {}

    result = _object(answer.get("result"))

    if result.get("isError") is True:
        content = result.get("content")
        first = _object(content[0]) if isinstance(content, list) and content else {}

        return {"outcome": "tool_error", **keep(first.get("text"))}

    return {"outcome": "ok"}


class McpMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        mettr: Mettr | None = None,
        *,
        user: Callable[[Scope], str | None] | None = None,
        staff: Callable[[Scope], bool] | None = None,
        errors: bool = False,
    ) -> None:
        self.app = app
        self.mettr = mettr if mettr is not None else Mettr()
        self._user = user
        self._staff = staff
        self._errors = errors
        self._clients: OrderedDict[str, tuple[str, str | None]] = OrderedDict()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)

            return

        # mettr's own middleware sends no crawl, 404 or timing for it.
        scope["mettr.mcp"] = True

        if scope["method"] != "POST":
            await self.app(scope, receive, send)

            return

        body = b""
        more = True

        while more:
            message = await receive()
            body += message.get("body", b"")
            more = bool(message.get("more_body", False))

        replayed = False

        async def replay() -> Message:
            nonlocal replayed

            if replayed:
                return await receive()

            replayed = True

            return {"type": "http.request", "body": body, "more_body": False}

        calls = [
            message
            for message in _messages(body)
            if isinstance(message, dict) and message.get("id") is not None and message.get("method") in MCP_METHODS
        ]

        if not calls:
            await self.app(scope, replay, send)

            return

        started = time.perf_counter()
        status = 500
        headers: dict[str, str] = {}
        answer = b""

        async def capture(message: Message) -> None:
            nonlocal status, headers, answer

            if message["type"] == "http.response.start":
                status = int(message["status"])
                headers = {
                    name.decode("latin-1").lower(): value.decode("latin-1")
                    for name, value in message.get("headers", [])
                }
            elif message["type"] == "http.response.body" and len(answer) < _MAX_ANSWER:
                answer += message.get("body", b"")

            await send(message)

        try:
            await self.app(scope, replay, capture)
        finally:
            # Counting never stands in the call's way.
            with contextlib.suppress(Exception):
                self._record(scope, calls, status, headers, answer, (time.perf_counter() - started) * 1000)

    def _record(
        self,
        scope: Scope,
        calls: list[dict[str, Any]],
        status: int,
        headers: dict[str, str],
        answer: bytes,
        ms: float,
    ) -> None:
        answers = _answers(answer, headers.get("content-type", ""))
        request = {name.decode("latin-1").lower(): value.decode("latin-1") for name, value in scope.get("headers", [])}
        session = request.get("mcp-session-id") or headers.get("mcp-session-id")
        hashed = hashlib.sha256(session.encode()).hexdigest() if session else None
        visitor = Visitor(
            user_id=self._user(scope) if self._user is not None else None,
            staff=self._staff(scope) if self._staff is not None else False,
        )

        for call in calls:
            name = MCP_METHODS[call["method"]]
            params = _object(call.get("params"))
            meta = _object(params.get("_meta"))
            client = self._client(call["method"], params, meta, hashed, request.get("user-agent", ""))
            target = _TARGETS.get(name)
            what = _text(params.get("uri") if call["method"] == "resources/read" else params.get("name"), 200)

            if what is not None and call["method"] == "resources/read":
                what = re.sub(r"[?#].*$", "", what, flags=re.DOTALL)

            protocol = (
                meta.get(MCP_META_PROTOCOL_VERSION)
                or (params.get("protocolVersion") if call["method"] == "initialize" else None)
                or request.get("mcp-protocol-version")
            )
            props = {
                **({target: what} if target is not None and what else {}),
                "client": client[0],
                "client_version": client[1],
                "protocol": _text(protocol, 20),
                **_outcome(status, answers.get(_key(call["id"])), self._errors),
                "duration_ms": round(ms),
                # Names the visitor when no user is signed in; never the session itself.
                "session": hashed,
            }

            self.mettr.record(
                {
                    "type": "event",
                    "name": name,
                    "url": None,
                    "props": {k: v for k, v in props.items() if v is not None},
                },
                visitor,
            )

    def _client(
        self, method: str, params: dict[str, Any], meta: dict[str, Any], session: str | None, user_agent: str
    ) -> tuple[str | None, str | None]:
        """
        The client by what it said of itself: in each request since MCP
        2026-07-28, in its initialize before (remembered for its session),
        else the first word of its user agent ("Claude-User", "Cursor").
        """
        info = _object(meta.get(MCP_META_CLIENT_INFO) or (params.get("clientInfo") if method == "initialize" else None))
        name = _text(info.get("name"), 100)

        if name is not None:
            said = (name, _text(info.get("version"), 50))

            if session is not None:
                self._clients[session] = said
                self._clients.move_to_end(session)

                while len(self._clients) > _SESSIONS:
                    self._clients.popitem(last=False)

            return said

        if session is not None and session in self._clients:
            return self._clients[session]

        word = re.match(r"[^\s/;(]+", user_agent)

        return (word[0][:100] if word else None, None)
