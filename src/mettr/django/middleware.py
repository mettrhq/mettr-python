from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

from asgiref.sync import iscoroutinefunction, markcoroutinefunction, sync_to_async
from django.http import HttpRequest, HttpResponse, HttpResponseBase, JsonResponse

from mettr.django._client import get_mettr, visitor

GetResponse = Callable[[HttpRequest], HttpResponseBase] | Callable[[HttpRequest], Awaitable[HttpResponseBase]]


class MettrMiddleware:
    """
    Serves the first-party proxy (/_live/script.js, /_live/events), and once
    a response is ready sends a crawler's visit as a crawl, a 404 as an error,
    an exception by its class and a sample of response times. Put it after
    AuthenticationMiddleware, so events carry the user. Sync and async alike.
    """

    sync_capable = True
    async_capable = True

    def __init__(self, get_response: GetResponse) -> None:
        self.get_response = get_response
        self.is_async = iscoroutinefunction(get_response)

        if self.is_async:
            markcoroutinefunction(self)

    def __call__(self, request: HttpRequest) -> Any:
        if self.is_async:
            return self.__acall__(request)

        started = time.perf_counter()
        proxied = self._proxy(request)

        if proxied is not None:
            return proxied

        response = self.get_response(request)
        self._finished(request, response, started)  # type: ignore[arg-type]

        return response

    async def __acall__(self, request: HttpRequest) -> HttpResponseBase:
        started = time.perf_counter()
        # The script is fetched over the network once an hour: off the event loop.
        proxied = await sync_to_async(self._proxy)(request)

        if proxied is not None:
            return proxied

        response: HttpResponseBase = await self.get_response(request)  # type: ignore[misc]
        await sync_to_async(self._finished)(request, response, started)

        return response

    def process_exception(self, request: HttpRequest, exception: Exception) -> None:
        get_mettr().exception(exception, visitor(request))

    def _proxy(self, request: HttpRequest) -> HttpResponse | None:
        mettr = get_mettr()

        if mettr.proxy_path is None:
            return None

        if request.method == "GET" and request.path == f"/{mettr.proxy_path}/script.js":
            script = mettr.proxy_script()
            response = HttpResponse(script.body, status=script.status)

            for name, value in script.headers.items():
                response[name] = value

            return response

        if request.method == "POST" and request.path == f"/{mettr.proxy_path}/events":
            status, body = mettr.proxy_events(request.body, visitor(request))

            return JsonResponse(body, status=status)

        return None

    def _finished(self, request: HttpRequest, response: HttpResponseBase, started: float) -> None:
        match = getattr(request, "resolver_match", None)

        get_mettr().finished(
            response.status_code,
            (time.perf_counter() - started) * 1000,
            getattr(match, "route", None) or None,
            visitor(request),
        )
