from __future__ import annotations

import json
import sys
from collections.abc import Callable
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from flask import Flask, abort, render_template_string

from mettr import Mettr
from mettr.flask import MettrFlask
from tests.conftest import FakeTransport, untimed

Make = Callable[..., Mettr]


def flask(mettr: Mettr, **options: Any) -> Flask:
    app = Flask(__name__)
    app.config["PROPAGATE_EXCEPTIONS"] = False

    @app.get("/posts/<int:pk>")
    def post(pk: int) -> str:
        return "post"

    @app.get("/boom")
    def boom() -> str:
        raise ZeroDivisionError("secret")

    @app.get("/gone")
    def gone() -> str:
        abort(410)

    @app.get("/page")
    def page() -> str:
        return render_template_string("{{ mettr_script() }}")

    MettrFlask(mettr=mettr, **options).init_app(app)

    return app


def test_sends_404s_crawls_exceptions_and_timings_by_route(make: Make, transport: FakeTransport) -> None:
    mettr = make(random=lambda: 0.0)
    client = flask(mettr, user=lambda: "42").test_client()

    client.get("/nope?x=1", headers={"User-Agent": "Mozilla/5.0", "Referer": "http://localhost/docs"})
    client.get("/posts/1", headers={"User-Agent": "YandexBot/3.0"})
    client.get("/gone")
    client.get("/boom")
    mettr.flush()

    assert [(event["type"], event.get("name"), event.get("props")) for event in untimed(transport.events())] == [
        ("error", "404", None),
        ("event", "response_time", {"ms": 0, "route": "(none)", "status": 404}),
        ("crawl", None, {"status": 200}),
        ("event", "response_time", {"ms": 0, "route": "/posts/<int:pk>", "status": 200}),
        ("event", "response_time", {"ms": 0, "route": "/gone", "status": 410}),
        ("error", "exception", {"class": "ZeroDivisionError"}),
        ("event", "response_time", {"ms": 0, "route": "/boom", "status": 500}),
    ]
    assert transport.events()[0]["url"] == "http://localhost/nope?x=1"
    assert transport.events()[0]["user_id"] == "42"
    # The 404 goes with the page the visitor came from; its timing does not.
    assert transport.events()[0]["referrer"] == "http://localhost/docs"
    assert "referrer" not in transport.events()[1]


def test_serves_the_proxy(make: Make, transport: FakeTransport) -> None:
    mettr = make(random=lambda: 0.0)
    client = flask(mettr, staff=lambda: False, trust_forwarded=True).test_client()

    script = client.get("/_live/script.js")
    assert (script.status_code, script.text, script.headers["Cache-Control"]) == (
        200,
        "/* s */",
        "public, max-age=3600",
    )

    posted = client.post(
        "/_live/events",
        data=json.dumps({"key": "pk_test", "type": "pageview", "url": "https://example.com/"}),
        headers={"X-Forwarded-For": "198.51.100.9"},
    )
    assert (posted.status_code, posted.json) == (202, {"accepted": 1})
    mettr.flush()

    assert transport.events() == [
        {"type": "pageview", "url": "https://example.com/", "ip": "198.51.100.9", "user_agent": "Werkzeug/3.1.9"}
    ]


def test_writes_the_script_tag(make: Make) -> None:
    assert flask(make()).test_client().get("/page").text == (
        '<script defer data-key="pk_test" data-api="/_live/events" src="/_live/script.js"></script>'
    )


def test_adds_no_routes_without_a_proxy(make: Make) -> None:
    assert flask(make(proxy_path=None)).test_client().get("/_live/script.js").status_code == 404


def test_reads_flask_login(make: Make, transport: FakeTransport, monkeypatch: pytest.MonkeyPatch) -> None:
    module = ModuleType("flask_login")
    module.current_user = SimpleNamespace(is_authenticated=True, get_id=lambda: 7)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "flask_login", module)

    mettr = make()
    flask(mettr).test_client().get("/nope")

    module.current_user = SimpleNamespace(is_authenticated=False)  # type: ignore[attr-defined]
    flask(mettr).test_client().get("/nope")
    mettr.flush()

    assert [event.get("user_id") for event in transport.events()] == ["7", None]


def test_without_flask_login_there_is_no_user(
    make: Make, transport: FakeTransport, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "flask_login", None)
    mettr = make()
    app = Flask(__name__)
    MettrFlask(app, mettr)
    app.test_client().get("/nope")
    mettr.flush()

    assert "user_id" not in transport.events()[0]


def test_takes_the_environments_client_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("METTR_SECRET_KEY", "sk_env")

    assert MettrFlask().mettr.secret_key == "sk_env"
