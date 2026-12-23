from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

import pytest
from django.test import RequestFactory
from flask import Flask
from starlette.requests import Request

from mettr import Mettr, Visitor, visitor_place
from mettr._contract import PLACE_HEADER
from mettr.django import visitor as django_visitor
from mettr.flask import MettrFlask
from mettr.starlette import visitor as starlette_visitor
from tests.conftest import FakeTransport

CLOUDFLARE = "104.16.0.1"
KYIV = {"country": "UA", "city": "Kyiv"}


def placed(headers: dict[str, str], relay: str | None = CLOUDFLARE) -> Any:
    return visitor_place(relay, headers.get)


def handed(place: Any) -> dict[str, str]:
    return {PLACE_HEADER: quote(json.dumps(place)), "CF-IPCountry": "DE"}


@pytest.fixture(autouse=True)
def _no_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("METTR_WORKER", raising=False)


def test_the_place_in_cloudflares_headers() -> None:
    assert placed(
        {
            "CF-IPCountry": "PL",
            "CF-Region": "Lesser Poland",
            "CF-Region-Code": "12",
            "CF-IPCity": "Krak\u00c3\u00b3w",
            "CF-IPLatitude": "50.06",
            "CF-IPLongitude": "19.94",
            "CF-Timezone": "Europe/Warsaw",
        }
    ) == {
        "country": "PL",
        "region": "Lesser Poland",
        "region_code": "12",
        "city": "Krak\u00f3w",
        "lat": 50.06,
        "lon": 19.94,
        "timezone": "Europe/Warsaw",
    }
    # Read as UTF-8 already.
    assert placed({"CF-IPCountry": "PL", "CF-IPCity": "Krak\u00f3w"}) == {"country": "PL", "city": "Krak\u00f3w"}


def test_leaves_out_what_mettr_would_refuse() -> None:
    odd = {"CF-IPCountry": "UA", "CF-IPLatitude": "91", "CF-IPLongitude": "nan", "CF-Timezone": "a b"}

    assert placed(odd) == {"country": "UA"}


@pytest.mark.parametrize("headers", [{}, {"CF-IPCountry": "XX"}, {"CF-IPCountry": "T1"}])
def test_no_place_without_a_country(headers: dict[str, str]) -> None:
    assert placed(headers) is None


def test_no_place_away_from_cloudflare() -> None:
    assert placed({"CF-IPCountry": "UA"}, "203.0.113.7") is None
    assert placed({"CF-IPCountry": "UA"}, None) is None


def test_the_relay_may_be_the_visitors_address_already() -> None:
    def headers(connecting: str) -> dict[str, str]:
        return {"CF-IPCountry": "UA", "CF-Connecting-IP": connecting}

    assert placed(headers("203.0.113.9"), "::ffff:203.0.113.9") == {"country": "UA"}
    assert placed(headers("2001:DB8:0::7"), "2001:db8::7") == {"country": "UA"}
    assert placed(headers("203.0.113.9"), "198.51.100.4") is None
    assert placed(headers("nonsense"), "nonsense") is None


def test_the_workers_place_once_it_is_on(monkeypatch: pytest.MonkeyPatch) -> None:
    assert placed(handed(KYIV)) == {"country": "DE"}

    monkeypatch.setenv("METTR_WORKER", "true")

    assert placed(handed(KYIV)) == KYIV
    assert placed(handed("nonsense")) == {"country": "DE"}
    assert placed({PLACE_HEADER: "{", "CF-IPCountry": "DE"}) == {"country": "DE"}
    assert placed(handed(KYIV), "203.0.113.7") is None


def test_every_framework_reads_it() -> None:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "query_string": b"",
        "client": (CLOUDFLARE, 1),
        "headers": [(b"host", b"example.com"), (b"cf-ipcountry", b"UA")],
    }
    app = Flask(__name__)
    extension = MettrFlask(app, Mettr(enabled=False))

    assert starlette_visitor(Request(scope)).place == {"country": "UA"}
    assert django_visitor(
        RequestFactory().get("/", HTTP_CF_IPCOUNTRY="UA", REMOTE_ADDR=CLOUDFLARE), user=object()
    ).place == {"country": "UA"}

    with app.test_request_context("/", headers={"CF-IPCountry": "UA"}, environ_base={"REMOTE_ADDR": CLOUDFLARE}):
        assert extension.visitor().place == {"country": "UA"}


def test_an_event_carries_its_visitors_place(make: Callable[..., Mettr], transport: FakeTransport) -> None:
    mettr = make()
    visitor = Visitor(ip="198.51.100.9", place=KYIV)
    mettr.event("signup", None, visitor)
    mettr.record({"type": "event", "name": "other", "ip": "198.51.100.1"}, visitor)
    mettr.flush()

    assert [event.get("place") for event in transport.events()] == [KYIV, None]
