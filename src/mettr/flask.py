"""
mettr for Flask: MettrFlask(app), or MettrFlask().init_app(app) in a factory.
{{ mettr_script() }} in the base template's <head>.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from flask import Flask, Response, g, got_request_exception, jsonify, request
from markupsafe import Markup

from mettr._client import Mettr, Visitor
from mettr._contract import PROXY_MAX_BYTES
from mettr._ip import forwarded_for, visitor_ip
from mettr._place import visitor_place


def _user() -> str | None:
    """Flask-Login's current user, when it is installed and someone is signed in."""
    try:
        from flask_login import current_user
    except ImportError:
        return None

    return str(current_user.get_id()) if getattr(current_user, "is_authenticated", False) else None


class MettrFlask:
    """
    Serves the first-party proxy, and sends a crawler's visit as a crawl, a
    404 as an error, an exception by its class and a sample of response
    times. request.remote_addr is the relay: wrap the app in ProxyFix behind
    a proxy of your own (or pass trust_forwarded).
    """

    def __init__(
        self,
        app: Flask | None = None,
        mettr: Mettr | None = None,
        *,
        user: Callable[[], str | None] = _user,
        staff: Callable[[], bool] | None = None,
        trust_forwarded: bool = False,
    ) -> None:
        self.mettr = mettr if mettr is not None else Mettr()
        self._user = user
        self._staff = staff
        self._trust_forwarded = trust_forwarded

        if app is not None:
            self.init_app(app)

    def init_app(self, app: Flask) -> None:
        app.extensions["mettr"] = self
        app.before_request(self._before)
        app.after_request(self._after)
        got_request_exception.connect(self._exception, app, weak=False)
        app.jinja_env.globals["mettr_script"] = lambda: Markup(self.mettr.script_tag())  # noqa: S704 (escaped by the client)

        proxy = self.mettr.proxy_path

        if proxy is not None:
            app.add_url_rule(f"/{proxy}/script.js", "mettr_script_js", self._script, methods=["GET"])
            app.add_url_rule(f"/{proxy}/events", "mettr_events", self._events, methods=["POST"])

    def visitor(self) -> Visitor:
        """The visitor of the current request, for the app's own events."""
        relay = (forwarded_for(request.headers.get("X-Forwarded-For")) if self._trust_forwarded else None) or (
            request.remote_addr
        )

        return Visitor(
            url=request.url,
            ip=visitor_ip(relay, request.headers.get("CF-Connecting-IP")),
            user_agent=request.headers.get("User-Agent") or None,
            user_id=self._user(),
            staff=self._staff() if self._staff is not None else False,
            referrer=request.headers.get("Referer"),
            place=visitor_place(relay, request.headers.get),
        )

    def _before(self) -> None:
        g.mettr_started = time.perf_counter()

    def _after(self, response: Response) -> Response:
        rule = request.url_rule

        if not self.mettr.is_proxy(request.path):
            self.mettr.finished(
                response.status_code,
                (time.perf_counter() - g.get("mettr_started", time.perf_counter())) * 1000,
                rule.rule if rule is not None else None,
                self.visitor(),
            )

        return response

    def _exception(self, sender: Any, exception: BaseException, **_: Any) -> None:
        self.mettr.exception(exception, self.visitor())

    def _script(self) -> Response:
        script = self.mettr.proxy_script()

        return Response(script.body, status=script.status, headers=script.headers)

    def _events(self) -> tuple[Response, int]:
        # No further than one byte past the cap.
        status, body = self.mettr.proxy_events(request.stream.read(PROXY_MAX_BYTES + 1), self.visitor())

        return jsonify(body), status
