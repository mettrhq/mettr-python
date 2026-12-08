from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import AsyncClient, Client, RequestFactory, override_settings

from mettr.django import MettrMiddleware, get_mettr, reset_mettr, visitor
from tests.conftest import FakeTransport


@pytest.fixture(autouse=True)
def fake(transport: FakeTransport) -> Iterator[FakeTransport]:
    reset_mettr()
    mettr = get_mettr()
    mettr._transport = transport
    mettr._random = lambda: 1.0

    yield transport

    reset_mettr()


def flushed(transport: FakeTransport) -> list[dict[str, Any]]:
    get_mettr().flush()

    return transport.events()


@pytest.mark.django_db
class TestMiddleware:
    def test_sends_404s_crawls_and_exceptions(self, fake: FakeTransport) -> None:
        client = Client(raise_request_exception=False)

        client.get(
            "/nope/?x=1",
            HTTP_USER_AGENT="Mozilla/5.0",
            REMOTE_ADDR="203.0.113.7",
            HTTP_REFERER="http://testserver/docs/",
        )
        client.get("/posts/1/", HTTP_USER_AGENT="Amazonbot/0.1")
        client.get("/boom/")

        assert flushed(fake) == [
            {
                "type": "error",
                "name": "404",
                "url": "http://testserver/nope/?x=1",
                "ip": "203.0.113.7",
                "user_agent": "Mozilla/5.0",
                # The page they came from: a broken link, not a guess.
                "referrer": "http://testserver/docs/",
            },
            {
                "type": "crawl",
                "props": {"status": 200},
                "url": "http://testserver/posts/1/",
                "ip": "127.0.0.1",
                "user_agent": "Amazonbot/0.1",
            },
            {
                "type": "error",
                "name": "exception",
                "props": {"class": "LookupError"},
                "url": "http://testserver/boom/",
                "ip": "127.0.0.1",
            },
        ]

    def test_sends_a_sample_of_response_times_by_route(self, fake: FakeTransport) -> None:
        get_mettr()._random = lambda: 0.0
        Client().get("/posts/1/")

        assert [event["props"]["route"] for event in flushed(fake)] == ["posts/<int:pk>/"]

    def test_runs_in_an_async_stack(self, fake: FakeTransport) -> None:
        import asyncio

        get_mettr()._random = lambda: 0.0

        async def go() -> None:
            client = AsyncClient()
            await client.get("/async/")
            await client.get("/_live/script.js")

        asyncio.run(go())

        assert [event["props"]["route"] for event in flushed(fake)] == ["async/"]

    def test_events_carry_the_signed_in_user_and_staff_send_nothing(self, fake: FakeTransport) -> None:
        user = get_user_model().objects.create_user("ada", password="x")
        get_mettr().flush()
        fake.sent.clear()
        client = Client()
        client.get("/sign-in/")
        client.get("/nope/")

        user.is_staff = True
        user.save()
        client.get("/nope/")

        events = flushed(fake)
        assert [(event["name"], event.get("user_id")) for event in events] == [
            ("login", str(user.pk)),
            ("404", str(user.pk)),
        ]

    def test_staff_count_when_told(self, fake: FakeTransport) -> None:
        with override_settings(METTR={"SECRET_KEY": "sk", "STAFF": False, "FLUSH_INTERVAL": 0, "TRACK_LOGINS": False}):
            get_mettr()._transport = fake
            # The settings make a new client: no sampled response times, or
            # one request in twenty adds one.
            get_mettr()._random = lambda: 1.0
            get_user_model().objects.create_user("ada", password="x", is_staff=True)
            client = Client()
            client.get("/sign-in/")
            client.get("/nope/")

            assert [event["name"] for event in flushed(fake)] == ["signup", "404"]

    def test_a_signup_is_the_new_users(self, fake: FakeTransport) -> None:
        user = get_user_model().objects.create_user("grace")
        user.save()

        assert flushed(fake) == [{"type": "event", "name": "signup", "user_id": str(user.pk)}]

        with override_settings(METTR={"SECRET_KEY": "sk", "TRACK_SIGNUPS": False, "FLUSH_INTERVAL": 0}):
            get_mettr()._transport = fake
            get_user_model().objects.create_user("linus")
            assert get_mettr().flush() is True

    def test_serves_the_proxy_without_csrf(self, fake: FakeTransport) -> None:
        client = Client(enforce_csrf_checks=True)

        script = client.get("/_live/script.js")
        assert (script.status_code, script.content, script["Cache-Control"]) == (
            200,
            b"/* s */",
            "public, max-age=3600",
        )

        posted = client.post(
            "/_live/events",
            json.dumps({"key": "pk_test", "type": "pageview", "url": "https://example.com/"}),
            content_type="text/plain",
            HTTP_USER_AGENT="Mozilla/5.0",
        )
        assert (posted.status_code, posted.json()) == (202, {"accepted": 1})

        assert flushed(fake) == [
            {"type": "pageview", "url": "https://example.com/", "ip": "127.0.0.1", "user_agent": "Mozilla/5.0"}
        ]

    def test_leaves_the_path_alone_without_a_proxy(self, fake: FakeTransport) -> None:
        with override_settings(METTR={"SECRET_KEY": "sk", "PROXY_PATH": None, "FLUSH_INTERVAL": 0}):
            assert Client().get("/_live/script.js").status_code == 404


class TestVisitor:
    def test_trusts_x_forwarded_for_when_told_and_cloudflare_from_its_ranges(self) -> None:
        request = RequestFactory().get(
            "/a", HTTP_X_FORWARDED_FOR="104.16.0.1", HTTP_CF_CONNECTING_IP="198.51.100.9", REMOTE_ADDR="10.0.0.1"
        )

        assert visitor(request).ip == "10.0.0.1"

        with override_settings(METTR={"TRUST_FORWARDED": True}):
            assert visitor(request).ip == "198.51.100.9"

    def test_a_host_the_site_does_not_serve_gives_the_path(self) -> None:
        request = RequestFactory().get("/a?b=1", HTTP_HOST="evil.test")

        assert visitor(request).url == "/a?b=1"


class TestSettings:
    def test_off_while_debug_unless_told(self) -> None:
        with override_settings(DEBUG=True):
            assert get_mettr().enabled is False

        with override_settings(DEBUG=True, METTR={"SECRET_KEY": "sk", "ENABLED": True}):
            assert get_mettr().enabled is True

    def test_other_settings_keep_the_client(self) -> None:
        mettr = get_mettr()

        with override_settings(USE_TZ=False):
            assert get_mettr() is mettr


def test_the_template_tag_writes_the_script() -> None:
    response = Client().get("/page/")

    assert (
        response.content
        == b'<script defer data-key="pk_test" data-api="/_live/events" src="/_live/script.js"></script>'
    )


def test_middleware_wraps_any_get_response() -> None:
    assert MettrMiddleware(lambda request: None).is_async is False  # type: ignore[arg-type,return-value]
