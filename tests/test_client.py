from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from mettr import VERSION, Mettr, Visitor
from mettr._client import MAX_REFERRER
from tests.conftest import FakeTransport

VISITOR = Visitor(url="https://example.com/pricing?plan=pro", ip="203.0.113.7", user_agent="Mozilla/5.0", user_id="42")
SEEN = {"url": VISITOR.url, "ip": "203.0.113.7", "user_agent": "Mozilla/5.0", "user_id": "42"}

Make = Callable[..., Mettr]


class TestSettings:
    def test_come_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("METTR_SECRET_KEY", "sk_env")
        monkeypatch.setenv("METTR_PUBLIC_KEY", "pk_env")
        monkeypatch.setenv("METTR_ENDPOINT", "https://mettr.example/")
        monkeypatch.setenv("METTR_PROXY_PATH", "/stats/")
        mettr = Mettr()

        assert (mettr.secret_key, mettr.public_key, mettr.endpoint, mettr.proxy_path) == (
            "sk_env",
            "pk_env",
            "https://mettr.example",
            "stats",
        )
        assert mettr.enabled is True

    def test_mettr_is_on_once_a_key_is_set_unless_told(self, monkeypatch: pytest.MonkeyPatch) -> None:
        assert Mettr().enabled is False
        assert Mettr(public_key="pk").enabled is True

        monkeypatch.setenv("METTR_ENABLED", "off")
        assert Mettr(secret_key="sk").enabled is False

        monkeypatch.setenv("METTR_ENABLED", "true")
        assert Mettr().enabled is True
        assert Mettr(enabled=False).enabled is False

        monkeypatch.setenv("METTR_ENABLED", "")
        assert Mettr().enabled is False

    def test_the_proxy_path(self) -> None:
        assert Mettr().proxy_path == "_live"
        assert Mettr(proxy_path=None).proxy_path is None
        assert Mettr(proxy_path="").proxy_path is None
        assert Mettr(proxy_path="/").proxy_path is None


class TestEvents:
    def test_carry_what_the_request_knows_of_the_visitor(self, make: Make, transport: FakeTransport) -> None:
        mettr = make()

        mettr.event("signup", {"plan": "pro"}, VISITOR)
        mettr.error("PaymentFailed", None, VISITOR)
        mettr.revenue("order", 49.5, "EUR", {"items": 2}, VISITOR)
        mettr.event("export")
        assert mettr.flush() is True

        url, _, headers = transport.sent[0]
        assert url == "https://mettr.app/api/v1/events"
        assert headers == {
            "Authorization": "Bearer sk_test",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"mettr-python/{VERSION}",
        }
        assert transport.events() == [
            {"type": "event", "name": "signup", "props": {"plan": "pro"}, **SEEN},
            {"type": "error", "name": "PaymentFailed", **SEEN},
            {
                "type": "revenue",
                "name": "order",
                "revenue": {"amount": 49.5, "currency": "EUR"},
                "props": {"items": 2},
                **SEEN,
            },
            {"type": "event", "name": "export"},
        ]

    def test_keep_an_address_of_their_own_even_none(self, make: Make, transport: FakeTransport) -> None:
        mettr = make()

        mettr.record({"type": "event", "name": "a", "url": "https://example.com/own", "props": {}}, VISITOR)
        mettr.record({"type": "presence", "url": None}, VISITOR)
        mettr.record({"type": "event", "name": "b", "user_id": "7", "ip": "198.51.100.1", "user_agent": "X"}, VISITOR)
        mettr.flush()

        assert transport.events() == [
            {"type": "event", "name": "a", **SEEN, "url": "https://example.com/own"},
            {"type": "presence", "ip": "203.0.113.7", "user_agent": "Mozilla/5.0", "user_id": "42"},
            {"type": "event", "name": "b", "url": VISITOR.url, "ip": "198.51.100.1", "user_agent": "X", "user_id": "7"},
        ]

    def test_a_crawl_is_nobodys(self, make: Make, transport: FakeTransport) -> None:
        mettr = make()
        mettr.crawl(200, Visitor(url="https://example.com/", user_agent="GPTBot", user_id="42"))
        mettr.flush()

        assert transport.events() == [
            {"type": "crawl", "props": {"status": 200}, "url": "https://example.com/", "user_agent": "GPTBot"}
        ]

    def test_nothing_while_off_for_staff_or_on_an_ignored_path(self, make: Make, transport: FakeTransport) -> None:
        off = make(enabled=False)
        off.event("a")
        off.subscription("s", "active", 1, "USD")
        off.flush()
        assert transport.sent == []

        mettr = make(ignore=["up", "/health/*"])
        mettr.event("staff", None, Visitor(staff=True))
        mettr.event("up", None, Visitor(url="https://example.com/up?x=1"))
        mettr.event("health", None, Visitor(url="/health/db"))
        mettr.event("kept", None, Visitor(url="/upgrade"))
        mettr.event("root", None, Visitor(url="https://example.com"))
        mettr.flush()

        assert [event["name"] for event in transport.events()] == ["kept", "root"]

    def test_an_exception_goes_by_its_class_never_a_clients(self, make: Make, transport: FakeTransport) -> None:
        class PaymentFailedError(Exception):
            pass

        class NotFound(Exception):
            code = 404

        class Unavailable(Exception):
            status_code = 503

        mettr = make()
        mettr.exception(PaymentFailedError("card 4242 declined"))
        mettr.exception(NotFound())
        mettr.exception(Unavailable())
        mettr.flush()
        assert [event["props"] for event in transport.events()] == [
            {"class": "PaymentFailedError"},
            {"class": "Unavailable"},
        ]

        quiet = make(track_exceptions=False)
        quiet.exception(ValueError())
        assert quiet.flush() is True


class TestSending:
    def test_goes_in_batches_of_100(self, make: Make, transport: FakeTransport) -> None:
        assert make().send([{"type": "event", "name": f"e{n}"} for n in range(250)]) is True
        assert [len(body["events"]) for _, body, _ in transport.sent] == [100, 100, 50]

    def test_flushes_once_a_batch_is_full(self, make: Make, transport: FakeTransport) -> None:
        mettr = make()

        for _ in range(100):
            mettr.event("e")

        assert len(transport.sent) == 1

    def test_waits_the_flush_interval_in_the_background(self, make: Make, transport: FakeTransport) -> None:
        mettr = make(flush_interval=0.05)
        mettr.event("a")
        mettr.event("b")
        assert transport.sent == []

        deadline = time.monotonic() + 2
        while not transport.sent and time.monotonic() < deadline:
            time.sleep(0.01)

        assert [event["name"] for event in transport.events()] == ["a", "b"]

    def test_answers_false_and_tells_on_error_without_the_events(self, make: Make) -> None:
        errors: list[str] = []

        refused = make(transport=FakeTransport(422), on_error=errors.append)
        assert refused.send([{"type": "event", "name": "secret-thing"}]) is False

        unreachable = make(transport=FakeTransport(0), on_error=errors.append)
        assert unreachable.send([{"type": "event", "name": "x"}]) is False

        assert make(transport=FakeTransport(500)).send([{"type": "event", "name": "x"}]) is False
        assert errors == ["mettr answered 422 on /api/v1/events", "mettr could not be reached on /api/v1/events"]

    def test_nothing_without_a_secret_key_or_anything_to_send(self, make: Make, transport: FakeTransport) -> None:
        assert make(secret_key="").send([{"type": "event", "name": "x"}]) is False
        assert make().send([]) is False
        assert make().flush() is True
        assert transport.sent == []


class TestSubscriptionsHistoryAnnotations:
    def test_subscriptions_as_the_api_takes_them(self, make: Make, transport: FakeTransport) -> None:
        mettr = make()
        kyiv = timezone(timedelta(hours=2))

        mettr.subscription(
            "sub_1",
            "active",
            19,
            "USD",
            user_id="42",
            plan="Pro",
            started_at=datetime(2026, 1, 2, 5, 4, 5, tzinfo=kyiv),
            canceled_at=datetime(2026, 12, 1),
            changed_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )
        mettr.subscription("sub_2", "trialing", 190, "USD", interval="year", interval_count=2)
        mettr.flush()

        url, body, _ = transport.sent[0]
        assert url == "https://mettr.app/api/v1/subscriptions"
        assert body == {
            "subscriptions": [
                {
                    "id": "sub_1", "status": "active", "amount": 19, "currency": "USD", "interval": "month",
                    "interval_count": 1, "user_id": "42", "plan": "Pro", "started_at": "2026-01-02T03:04:05Z",
                    "canceled_at": "2026-12-01T00:00:00Z", "changed_at": "2026-12-01T00:00:00Z",
                },
                {
                    "id": "sub_2", "status": "trialing", "amount": 190, "currency": "USD", "interval": "year",
                    "interval_count": 2,
                },
            ]
        }  # fmt: skip

    def test_history_in_batches_of_1000(self, make: Make, transport: FakeTransport) -> None:
        rows: list[dict[str, Any]] = [
            {"type": "pageview", "url": "https://example.com/", "ts": "2025-01-01T00:00:00Z", "source_id": str(n)}
            for n in range(1500)
        ]

        assert make().import_events(rows) is True
        assert [(url, len(body["events"])) for url, body, _ in transport.sent] == [
            ("https://mettr.app/api/v1/import", 1000),
            ("https://mettr.app/api/v1/import", 500),
        ]

    def test_a_change_under_the_traffic_chart(self, make: Make, transport: FakeTransport) -> None:
        mettr = make()

        assert mettr.annotation(
            "Deployed v2", url="https://example.com/v2", ts=datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
        )
        assert mettr.annotation("Hotfix")
        assert [(url, body) for url, body, _ in transport.sent] == [
            (
                "https://mettr.app/api/v1/annotations",
                {"title": "Deployed v2", "url": "https://example.com/v2", "ts": "2026-12-03T10:00:00Z"},
            ),
            ("https://mettr.app/api/v1/annotations", {"title": "Hotfix"}),
        ]


class TestFinished:
    def test_a_crawlers_request_is_a_crawl_with_no_404(self, make: Make, transport: FakeTransport) -> None:
        mettr = make()
        mettr.finished(
            404, 3, None, Visitor(url="https://example.com/x", user_agent="Mozilla/5.0 (compatible; Googlebot/2.1)")
        )
        mettr.flush()

        assert [(event["type"], event["props"]) for event in transport.events()] == [("crawl", {"status": 404})]
        assert mettr.is_crawler(None) is False

    def test_a_feed_reader_is_a_crawler_and_a_cubot_phone_a_person(self, make: Make) -> None:
        mettr = make()
        cubot = "Mozilla/5.0 (Linux; Android 13; CUBOT KINGKONG 9) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36"

        assert mettr.is_crawler("Feedly/1.0 (+http://www.feedly.com/fetcher.html; 3 subscribers)") is True
        assert mettr.is_crawler("Mozilla/5.0 (compatible; Amzn-User/0.1)") is True
        assert mettr.is_crawler(cubot) is False
        # Asked again, the answer comes from what was kept.
        assert mettr.is_crawler(cubot) is False

    def test_a_persons_404_is_an_error(self, make: Make, transport: FakeTransport) -> None:
        mettr = make()
        mettr.finished(404, 3, None, VISITOR)
        mettr.finished(200, 3, None, VISITOR)
        mettr.flush()

        assert transport.events() == [{"type": "error", "name": "404", **SEEN}]

    def test_an_error_goes_with_the_page_the_visitor_came_from(self, make: Make, transport: FakeTransport) -> None:
        mettr = make()
        came = replace(VISITOR, referrer="https://example.com/docs")

        mettr.finished(404, 3, None, came)
        mettr.error("PaymentFailed", None, came)
        # One the event names wins, even on another kind of event.
        mettr.record({"type": "pageview", "referrer": "https://www.google.com/"}, came)
        mettr.event("signup", None, came)
        # Empty, or longer than mettr takes: left out.
        mettr.error("404", None, replace(VISITOR, referrer=""))
        mettr.error("404", None, replace(VISITOR, referrer="https://example.com/" + "a" * MAX_REFERRER))
        mettr.flush()

        assert [event.get("referrer") for event in transport.events()] == [
            "https://example.com/docs",
            "https://example.com/docs",
            "https://www.google.com/",
            None,
            None,
            None,
        ]

    def test_neither_when_told_not_to(self, make: Make, transport: FakeTransport) -> None:
        mettr = make(track_not_found=False, track_crawlers=False)
        mettr.finished(404, 3, None, VISITOR)
        mettr.finished(200, 3, None, Visitor(user_agent="GPTBot"))
        mettr.flush()

        assert transport.sent == []

    def test_a_sample_of_response_times_by_route(self, make: Make, transport: FakeTransport) -> None:
        mettr = make(random=lambda: 0.01)
        mettr.finished(200, 12.6, "/posts/<int:pk>", VISITOR)
        mettr.finished(500, 40, None, VISITOR)
        mettr.flush()

        assert [event["props"] for event in transport.events()] == [
            {"ms": 13, "route": "/posts/<int:pk>", "status": 200},
            {"ms": 40, "route": "(none)", "status": 500},
        ]

        never = make(random=lambda: 0.0, response_time_sample=0)
        never.finished(200, 1, None, VISITOR)
        assert never.flush() is True

    def test_nothing_for_the_proxys_own_path(self, make: Make, transport: FakeTransport) -> None:
        mettr = make(random=lambda: 0.0)
        mettr.finished(404, 1, None, Visitor(url="https://example.com/_live/nope"))
        mettr.flush()

        assert transport.sent == []
        assert mettr.is_proxy(None) is False
        assert make(proxy_path=None).is_proxy("/_live/events") is False
        assert mettr.ignores(None) is False


class TestScriptTag:
    def test_goes_through_the_proxy_path(self, make: Make) -> None:
        assert (
            make().script_tag()
            == '<script defer data-key="pk_test" data-api="/_live/events" src="/_live/script.js"></script>'
        )

    def test_comes_from_mettr_without_a_proxy_escaped(self, make: Make) -> None:
        assert make(proxy_path=None, public_key='pk_"x"').script_tag() == (
            '<script defer data-key="pk_&quot;x&quot;" src="https://mettr.app/script.js"></script>'
        )

    def test_is_empty_while_off_or_without_a_public_key(self, make: Make) -> None:
        assert make(enabled=False).script_tag() == ""
        assert make(public_key="").script_tag() == ""


class TestProxy:
    def test_serves_the_script_kept_for_an_hour(
        self, make: Make, transport: FakeTransport, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mettr = make()
        now = [1000.0]
        monkeypatch.setattr(time, "monotonic", lambda: now[0])

        script = mettr.proxy_script()
        assert (script.status, script.body) == (200, "/* s */")
        assert script.headers == {
            "Content-Type": "application/javascript; charset=utf-8",
            "Cache-Control": "public, max-age=3600",
        }
        mettr.proxy_script()
        assert transport.gets == 1

        now[0] += 3600
        mettr.proxy_script()
        assert transport.gets == 2

    def test_an_empty_script_for_a_minute_while_mettr_cannot_be_reached(self, make: Make) -> None:
        script = make(transport=FakeTransport(script=(0, ""))).proxy_script()

        assert script.body == "/* mettr is unavailable */"
        assert script.headers["Cache-Control"] == "public, max-age=60"

    def test_passes_on_only_what_a_browser_may_send(self, make: Make, transport: FakeTransport) -> None:
        mettr = make()
        body = {
            "key": "pk_test",
            "events": [
                {
                    "type": "pageview",
                    "url": "https://example.com/a",
                    "referrer": "https://google.com/",
                    "user_id": "forged",
                    "ts": "2020-01-01",
                },
                {"type": "revenue", "name": "fake", "revenue": {"amount": 1000, "currency": "USD"}},
                {
                    "type": "error",
                    "name": "js_error",
                    "url": "https://example.com/a",
                    "props": {"message": "x is not defined", "class": "ReferenceError", "line": 3},
                },
                {"type": "vital", "url": "https://example.com/a", "props": {"lcp": 1200}},
                {"type": "presence", "url": 42},
                "nonsense",
            ],
        }

        import json

        assert mettr.proxy_events(json.dumps(body), VISITOR) == (202, {"accepted": 4})
        mettr.flush()
        seen = {"ip": "203.0.113.7", "user_agent": "Mozilla/5.0", "user_id": "42"}
        assert transport.events() == [
            {"type": "pageview", "url": "https://example.com/a", "referrer": "https://google.com/", **seen},
            {
                "type": "error",
                "name": "js_error",
                "url": "https://example.com/a",
                "props": {"message": "x is not defined", "class": "ReferenceError", "line": 3},
                **seen,
            },
            {"type": "vital", "url": "https://example.com/a", "props": {"lcp": 1200}, **seen},
            {"type": "presence", **seen},
        ]

    def test_one_event_and_at_most_20(self, make: Make) -> None:
        import json

        mettr = make()
        assert mettr.proxy_events(b'{"key":"pk_test","type":"event","name":"x"}', Visitor()) == (202, {"accepted": 1})
        many = json.dumps({"key": "pk_test", "events": [{"type": "event", "name": "x"}] * 30})
        assert mettr.proxy_events(many, Visitor()) == (202, {"accepted": 20})

    def test_refuses_another_key_a_broken_body_and_one_too_large(self, make: Make) -> None:
        mettr = make()

        assert mettr.proxy_events('{"key":"pk_other"}', Visitor())[0] == 403
        assert mettr.proxy_events("{nope", Visitor())[0] == 403
        assert mettr.proxy_events('"pk_test"', Visitor())[0] == 403
        assert make(public_key="").proxy_events('{"key":""}', Visitor())[0] == 403
        assert mettr.proxy_events('{"key":"pk_test","x":"' + "a" * 70000 + '"}', Visitor()) == (
            413,
            {"message": "The body is too large."},
        )

    def test_a_visitor_with_a_field_changed(self, make: Make) -> None:
        assert make().with_visitor(VISITOR, user_id="7").user_id == "7"
