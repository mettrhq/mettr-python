"""mettr's client: collects events and sends them in batches, so a request never waits on mettr."""

from __future__ import annotations

import atexit
import fnmatch
import functools
import html
import json
import os
import random as _random
import re
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from mettr import _contract as contract
from mettr._transport import Transport, UrllibTransport

VERSION = "0.2.5"


@functools.lru_cache(maxsize=1024)
def _matches(pattern: re.Pattern[str], user_agent: str) -> bool:
    """Whether a pattern finds a user agent: kept, as the crawler pattern is long and the same few agents come back."""
    return pattern.search(user_agent) is not None


#: The longest referrer mettr takes: a longer one is left out.
MAX_REFERRER = 8000

Props = Mapping[str, "str | int | float | bool | None"]
Event = dict[str, Any]


@dataclass(frozen=True)
class Visitor:
    """What the current request knows of the visitor. mettr uses the address
    for the place and the visitor hash, and keeps nothing of it."""

    url: str | None = None
    ip: str | None = None
    user_agent: str | None = None
    user_id: str | None = None
    #: Staff (the site's own people): nothing of theirs is sent.
    staff: bool = False
    #: The page they came from (the Referer header): sent with errors
    #: alone, so mettr tells a broken link on the site from a scanner's
    #: guess, which comes with none.
    referrer: str | None = None
    #: Where they are, when known better than by the address (visitor_place).
    place: Mapping[str, str | float] | None = None


def _error_referrer(event: Event, visitor: Visitor) -> str | None:
    """An error's referrer as mettr takes it: the visitor's, unless the event
    names its own; none for an empty one or one too long. mettr strips its
    secrets before it keeps it."""
    referrer = event.get("referrer") or (visitor.referrer if event.get("type") == "error" else None)

    return referrer if referrer and len(referrer) <= MAX_REFERRER else None


@dataclass(frozen=True)
class ProxyResponse:
    status: int
    headers: dict[str, str]
    body: str


def _flag(value: str | None) -> bool | None:
    if value is None or value == "":
        return None

    return value.lower() in ("1", "true", "yes", "on")


def _moment(moment: datetime | None) -> str | None:
    if moment is None:
        return None

    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)

    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _defined(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def _chunks(items: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


_UNSET: Any = object()


class Mettr:
    """
    Sending never raises into the app: a failed batch answers False and is told
    to on_error, without its events.
    """

    def __init__(
        self,
        secret_key: str | None = None,
        public_key: str | None = None,
        *,
        endpoint: str | None = None,
        enabled: bool | None = None,
        proxy_path: str | None = _UNSET,
        timeout: float = contract.TIMEOUT_SECONDS,
        flush_interval: float = 1.0,
        response_time_sample: float = contract.RESPONSE_TIME_SAMPLE,
        crawler_pattern: re.Pattern[str] = contract.CRAWLER_PATTERN,
        ignore: Sequence[str] = ("/up",),
        track_not_found: bool = True,
        track_exceptions: bool = True,
        track_crawlers: bool = True,
        transport: Transport | None = None,
        on_error: Callable[[str], None] | None = None,
        random: Callable[[], float] = _random.random,
    ) -> None:
        """
        Settings come from the environment (METTR_SECRET_KEY, METTR_PUBLIC_KEY,
        METTR_ENDPOINT, METTR_ENABLED, METTR_PROXY_PATH); arguments win. mettr
        is on when METTR_ENABLED says so, or else once a key is set.

        flush_interval: seconds events wait to go together, sent from a
        background thread; 0 sends only on flush(), what a serverless
        function calls before it ends.
        """
        env = os.environ
        proxy = env.get("METTR_PROXY_PATH", contract.PROXY_PATH) if proxy_path is _UNSET else proxy_path

        self.secret_key = secret_key if secret_key is not None else env.get("METTR_SECRET_KEY")
        self.public_key = public_key if public_key is not None else env.get("METTR_PUBLIC_KEY")
        self.endpoint = (endpoint or env.get("METTR_ENDPOINT") or contract.DEFAULT_ENDPOINT).rstrip("/")
        told = _flag(env.get("METTR_ENABLED")) if enabled is None else enabled
        self.enabled = told if told is not None else bool(self.secret_key or self.public_key)
        self.proxy_path = (proxy.strip("/") or None) if proxy else None
        self.timeout = timeout
        self.flush_interval = flush_interval
        self.response_time_sample = response_time_sample
        self.crawler_pattern = crawler_pattern
        self.ignore = tuple(ignore)
        self.track_not_found = track_not_found
        self.track_exceptions = track_exceptions
        self.track_crawlers = track_crawlers
        self._transport: Transport = transport or UrllibTransport()
        self._on_error = on_error
        self._random = random
        self._lock = threading.Lock()
        self._events: list[Event] = []
        self._subscriptions: list[Event] = []
        self._timer: threading.Timer | None = None
        self._script: tuple[str, float] | None = None
        atexit.register(self.flush)

    # Events ---------------------------------------------------------------

    def event(self, name: str, props: Props | None = None, visitor: Visitor | None = None) -> None:
        """A custom event: mettr.event("signup", {"plan": "pro"}, Visitor(user_id="42"))."""
        self.record({"type": "event", "name": name, "props": props}, visitor)

    def error(self, name: str, props: Props | None = None, visitor: Visitor | None = None) -> None:
        """An error: a 404, an exception, anything that broke."""
        self.record({"type": "error", "name": name, "props": props}, visitor)

    def exception(self, error: BaseException, visitor: Visitor | None = None) -> None:
        """
        An exception as an error event: its class only, never the message (it
        may hold what the app's users typed). A client's error (a status under
        500: not found, a bad request) is the request's fault, not the app's.
        """
        status = getattr(error, "status_code", None)
        status = getattr(error, "code", None) if status is None else status

        if not self.track_exceptions or (isinstance(status, int) and status < 500):
            return

        self.error("exception", {"class": type(error).__name__}, visitor)

    def revenue(
        self, name: str, amount: float, currency: str, props: Props | None = None, visitor: Visitor | None = None
    ) -> None:
        """A payment: an amount in the currency's main unit, negative for a refund."""
        self.record(
            {"type": "revenue", "name": name, "revenue": {"amount": amount, "currency": currency}, "props": props},
            visitor,
        )

    def crawl(self, status: int, visitor: Visitor) -> None:
        """A crawler's request: the page and its status. mettr names the crawler."""
        self.record({"type": "crawl", "props": {"status": status}}, visitor)

    def record(self, event: Event, visitor: Visitor | None = None) -> None:
        """
        Adds an event with what the request knows of the visitor. Nothing is
        added while mettr is off, for staff, or on a path mettr ignores.
        """
        visitor = visitor or Visitor()

        if not self.enabled or visitor.staff or self.ignores(visitor.url):
            return

        props = event.get("props")
        kept = _defined(
            {
                **event,
                # An event that says its own address keeps it, even none.
                "url": event.get("url", visitor.url),
                "ip": event.get("ip") or visitor.ip,
                # The visitor's, so never beside an address the event names itself.
                "place": event.get("place") or (None if event.get("ip") else visitor.place),
                "user_agent": event.get("user_agent") or visitor.user_agent,
                "referrer": _error_referrer(event, visitor),
                # A crawl is nobody's (mettr refuses one with a user).
                "user_id": None if event.get("type") == "crawl" else event.get("user_id") or visitor.user_id,
                "props": dict(props) if props else None,
            }
        )

        with self._lock:
            self._events.append(kept)
            full = len(self._events) >= contract.BATCH

        self._schedule(full)

    def subscription(
        self,
        id: str,
        status: str,
        amount: float,
        currency: str,
        *,
        interval: str = "month",
        interval_count: int = 1,
        user_id: str | None = None,
        plan: str | None = None,
        started_at: datetime | None = None,
        canceled_at: datetime | None = None,
        changed_at: datetime | None = None,
    ) -> None:
        """
        A subscription of the app's own billing, as it is now, for MRR when
        mettr does not read the billing itself (not Stripe, Paddle or Polar).
        Send it whenever it changes, and every subscription once for the
        history. status: active or past_due (both pay), trialing, paused,
        canceled; amount: each cycle, before tax, in the main unit.
        """
        if not self.enabled:
            return

        item = _defined(
            {
                "id": id,
                "status": status,
                "amount": amount,
                "currency": currency,
                "interval": interval,
                "interval_count": interval_count,
                "user_id": user_id,
                "plan": plan,
                "started_at": _moment(started_at),
                "canceled_at": _moment(canceled_at),
                "changed_at": _moment(changed_at),
            }
        )

        with self._lock:
            self._subscriptions.append(item)

        self._schedule(False)

    # Sending --------------------------------------------------------------

    def flush(self) -> bool:
        """Sends what has been collected, now; what a serverless function calls before it ends."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

            events, self._events = self._events, []
            subscriptions, self._subscriptions = self._subscriptions, []

        sent_events = not events or self.send(events)
        sent_subscriptions = not subscriptions or self._post(
            contract.PATHS["subscriptions"], "subscriptions", subscriptions, contract.SUBSCRIPTIONS_BATCH
        )

        return sent_events and sent_subscriptions

    def send(self, events: Sequence[Event]) -> bool:
        """Sends events now, in batches of 100, as mettr's ingest API takes them."""
        return self._post(contract.PATHS["events"], "events", events, contract.BATCH)

    def import_events(self, events: Sequence[Event]) -> bool:
        """History (POST /api/v1/import), in batches of 1,000: each with ts and source_id."""
        return self._post(contract.PATHS["import"], "events", events, contract.IMPORT_BATCH)

    def annotation(self, title: str, *, url: str | None = None, ts: datetime | None = None) -> bool:
        """A change under the traffic chart, from a deploy script or CI."""
        return self._request(contract.PATHS["annotations"], _defined({"title": title, "url": url, "ts": _moment(ts)}))

    def _schedule(self, now: bool) -> None:
        if now:
            self.flush()

            return

        if self.flush_interval <= 0:
            return

        with self._lock:
            if self._timer is not None:
                return

            self._timer = threading.Timer(self.flush_interval, self.flush)
            # A waiting batch never keeps the process alive; atexit sends it.
            self._timer.daemon = True
            self._timer.start()

    def _post(self, path: str, key: str, items: Sequence[Event], size: int) -> bool:
        if not items:
            return False

        # A list, not a generator: every batch is sent, even after one fails.
        return all([self._request(path, {key: list(batch)}) for batch in _chunks(items, size)])  # noqa: C419

    def _request(self, path: str, body: Mapping[str, Any]) -> bool:
        if not self.secret_key:
            return False

        status = self._transport.post(
            self.endpoint + path,
            json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8"),
            {
                "Authorization": f"Bearer {self.secret_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": f"mettr-python/{VERSION}",
            },
            self.timeout,
        )

        if 200 <= status < 300:
            return True

        if self._on_error is not None:
            self._on_error(f"mettr answered {status} on {path}" if status else f"mettr could not be reached on {path}")

        return False

    # The middleware's side ------------------------------------------------

    def is_crawler(self, user_agent: str | None) -> bool:
        """Whether a user agent is a crawler's, as the middleware reads it."""
        return self.track_crawlers and bool(user_agent) and _matches(self.crawler_pattern, user_agent or "")

    def ignores(self, url: str | None) -> bool:
        """Whether a URL or path is one mettr sends nothing for (a * matches anything)."""
        if url is None:
            return False

        path = urlsplit(url).path or "/"

        return any(fnmatch.fnmatchcase(path, "/" + pattern.lstrip("/")) for pattern in self.ignore)

    def is_proxy(self, path: str | None) -> bool:
        """Whether a path is under the proxy path."""
        if self.proxy_path is None or path is None:
            return False

        return (urlsplit(path).path or "/").startswith(f"/{self.proxy_path}/")

    def finished(self, status: int, ms: float, route: str | None, visitor: Visitor) -> None:
        """
        What a framework's middleware calls once the response is known: a
        crawler's request becomes a crawl, a 404 an error, and a sample of
        requests sends its response time. mettr's own proxy path sends none.
        """
        if self.is_proxy(visitor.url):
            return

        if self.is_crawler(visitor.user_agent):
            # Its status says a 404 too: no error beside it.
            self.crawl(status, visitor)
        elif status == 404 and self.track_not_found:
            self.error("404", None, visitor)

        if self.response_time_sample > 0 and self._random() < self.response_time_sample:
            self.event("response_time", {"ms": round(ms), "route": route or "(none)", "status": status}, visitor)

    def script_attributes(self) -> dict[str, str] | None:
        """The script tag's attributes, or None while mettr is off."""
        if not self.enabled or not self.public_key:
            return None

        if self.proxy_path is None:
            return {"data-key": self.public_key, "src": self.endpoint + contract.PATHS["script"]}

        return {
            "data-key": self.public_key,
            "data-api": f"/{self.proxy_path}/events",
            "src": f"/{self.proxy_path}/script.js",
        }

    def script_tag(self) -> str:
        """The tag for the page's <head>: the script with the site's public key; empty while mettr is off."""
        attributes = self.script_attributes()

        if attributes is None:
            return ""

        return (
            "<script defer"
            + "".join(f' {name}="{html.escape(value)}"' for name, value in attributes.items())
            + "></script>"
        )

    def proxy_script(self) -> ProxyResponse:
        """
        GET {proxy}/script.js: mettr's browser script from your own domain,
        fetched once an hour and kept in memory. While mettr cannot be reached
        the page gets an empty script, tried again in a minute.
        """
        now = time.monotonic()
        cached = self._script

        if cached is None or cached[1] <= now:
            status, body = self._transport.get(self.endpoint + contract.PATHS["script"], self.timeout)

            if not 200 <= status < 300:
                return self._javascript("/* mettr is unavailable */", contract.SCRIPT_RETRY_SECONDS)

            cached = self._script = (body, now + contract.SCRIPT_CACHE_SECONDS)

        return self._javascript(cached[0], contract.SCRIPT_CACHE_SECONDS)

    def proxy_events(self, raw: bytes | str, visitor: Visitor) -> tuple[int, dict[str, Any]]:
        """
        POST {proxy}/events: the browser script's events, through your own
        domain. They go on with the secret key, carrying what only your server
        knows: the visitor's address and browser as they reached you, and the
        signed-in user. So only what a browser may say passes: the types and
        fields of the public key, never a time, a user, an address or revenue.
        """
        data = raw.encode("utf-8") if isinstance(raw, str) else raw

        if len(data) > contract.PROXY_MAX_BYTES:
            return 413, {"message": "The body is too large."}

        try:
            body = json.loads(data)
        except ValueError:
            body = None

        if not self.public_key or not isinstance(body, dict) or body.get("key") != self.public_key:
            return 403, {"message": "Not this site's key."}

        items = body["events"] if isinstance(body.get("events"), list) else [body]
        accepted = 0

        for item in items[: contract.PROXY_MAX_EVENTS]:
            if not isinstance(item, dict) or item.get("type") not in contract.PROXY_TYPES:
                continue

            kept = {field: value for field, value in item.items() if field in contract.PROXY_FIELDS}
            kept["url"] = item.get("url") if isinstance(item.get("url"), str) else None
            self.record(kept, visitor)
            accepted += 1

        return 202, {"accepted": accepted}

    def with_visitor(self, visitor: Visitor, **changes: Any) -> Visitor:
        """A visitor with some fields changed (the user once auth has run)."""
        return replace(visitor, **changes)

    @staticmethod
    def _javascript(body: str, max_age: int) -> ProxyResponse:
        return ProxyResponse(
            200,
            {"Content-Type": "application/javascript; charset=utf-8", "Cache-Control": f"public, max-age={max_age}"},
            body,
        )
