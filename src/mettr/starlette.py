"""
mettr for Starlette and FastAPI: app.add_middleware(MettrMiddleware, mettr=Mettr()).

A pure ASGI middleware (no BaseHTTPMiddleware): it serves the first-party
proxy, and sends a crawler's visit as a crawl, a 404 as an error, an
exception by its class and a sample of response times.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

import anyio.to_thread
from starlette.requests import Request

from mettr._client import Mettr, Visitor
from mettr._contract import PROXY_MAX_BYTES
from mettr._ip import forwarded_for, visitor_ip
from mettr._place import visitor_place

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def _user(request: Request) -> str | None:
    """The user id the app set (request.state.mettr_user_id), or Starlette's authenticated user's."""
    state = request.scope.get("state") or {}
    set_by_app = state.get("mettr_user_id") if isinstance(state, dict) else getattr(state, "mettr_user_id", None)

    if set_by_app is not None:
        return str(set_by_app)

    user = request.scope.get("user")

    if user is not None and getattr(user, "is_authenticated", False):
        return str(getattr(user, "identity", None) or getattr(user, "id", "")) or None

    return None


def visitor(
    request: Request,
    *,
    user: Callable[[Request], str | None] = _user,
    staff: Callable[[Request], bool] | None = None,
    trust_forwarded: bool = False,
) -> Visitor:
    """
    The visitor as the request shows them, for the app's own events:
    mettr.event("signup", {...}, visitor(request)). With trust_forwarded the
    first address of X-Forwarded-For is taken (an app behind its own proxy).
    """
    client = request.client.host if request.client is not None else None
    relay = (forwarded_for(request.headers.get("x-forwarded-for")) if trust_forwarded else None) or client

    return Visitor(
        url=str(request.url),
        ip=visitor_ip(relay, request.headers.get("cf-connecting-ip")),
        user_agent=request.headers.get("user-agent"),
        user_id=user(request),
        staff=staff(request) if staff is not None else False,
        referrer=request.headers.get("referer"),
        place=visitor_place(relay, request.headers.get),
    )


class MettrMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        mettr: Mettr | None = None,
        *,
        user: Callable[[Request], str | None] = _user,
        staff: Callable[[Request], bool] | None = None,
        trust_forwarded: bool = False,
    ) -> None:
        self.app = app
        self.mettr = mettr if mettr is not None else Mettr()
        self._user = user
        self._staff = staff
        self._trust_forwarded = trust_forwarded

    def _visitor(self, scope: Scope) -> Visitor:
        return visitor(Request(scope), user=self._user, staff=self._staff, trust_forwarded=self._trust_forwarded)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)

            return

        mettr = self.mettr
        path = scope["path"]

        if mettr.proxy_path is not None and scope["method"] == "GET" and path == f"/{mettr.proxy_path}/script.js":
            script = await anyio.to_thread.run_sync(mettr.proxy_script)
            await _respond(send, script.status, script.headers["Content-Type"], script.body, script.headers)

            return

        if mettr.proxy_path is not None and scope["method"] == "POST" and path == f"/{mettr.proxy_path}/events":
            status, body = mettr.proxy_events(await _read(receive), self._visitor(scope))
            await _respond(send, status, "application/json", json.dumps(body))

            return

        started = time.perf_counter()
        status_code = 500

        async def capture(message: Message) -> None:
            nonlocal status_code

            if message["type"] == "http.response.start":
                status_code = int(message["status"])

            await send(message)

        try:
            await self.app(scope, receive, capture)
        except Exception as error:
            mettr.exception(error, self._visitor(scope))
            raise
        finally:
            route = scope.get("route")
            # A call to the app's MCP server is sent as one (mettr.mcp): the
            # assistant's user agent often names it (Claude-User), so it
            # would pass for a crawler too.
            if scope.get("mettr.mcp") is not True:
                mettr.finished(
                    status_code,
                    (time.perf_counter() - started) * 1000,
                    getattr(route, "path", None),
                    self._visitor(scope),
                )


async def _read(receive: Receive) -> bytes:
    """The body, read no further than one byte past the cap."""
    body = b""

    while len(body) <= PROXY_MAX_BYTES:
        message = await receive()
        body += message.get("body", b"")

        if not message.get("more_body", False):
            break

    return body


async def _respond(
    send: Send, status: int, content_type: str, body: str, headers: dict[str, str] | None = None
) -> None:
    data = body.encode("utf-8")
    pairs = [(b"content-type", content_type.encode()), (b"content-length", str(len(data)).encode())]

    if headers is not None and "Cache-Control" in headers:
        pairs.append((b"cache-control", headers["Cache-Control"].encode()))

    await send({"type": "http.response.start", "status": status, "headers": pairs})
    await send({"type": "http.response.body", "body": data})
