from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from mettr import Mettr


class FakeTransport:
    """Answers as told and keeps what was sent; mettr's script is "/* s */"."""

    def __init__(self, status: int = 202, script: tuple[int, str] = (200, "/* s */")) -> None:
        self.status = status
        self.script = script
        self.sent: list[tuple[str, dict[str, Any], dict[str, str]]] = []
        self.gets = 0

    def post(self, url: str, body: bytes, headers: dict[str, str], timeout: float) -> int:
        self.sent.append((url, json.loads(body), headers))

        return self.status

    def get(self, url: str, timeout: float) -> tuple[int, str]:
        self.gets += 1

        return self.script

    def events(self) -> list[dict[str, Any]]:
        return [event for url, body, _ in self.sent if url.endswith("/api/v1/events") for event in body["events"]]


def untimed(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Events with a response time's milliseconds as 0: the clock is the machine's."""
    return [
        {**event, "props": {**event["props"], "ms": 0}} if "ms" in event.get("props", {}) else event for event in events
    ]


@pytest.fixture
def transport() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def make(transport: FakeTransport) -> Callable[..., Mettr]:
    """A client that is on, with both keys, sending only on flush()."""

    def build(**options: Any) -> Mettr:
        settings: dict[str, Any] = {
            "secret_key": "sk_test",
            "public_key": "pk_test",
            "enabled": True,
            "flush_interval": 0,
            "random": lambda: 1.0,
            "transport": transport,
        }
        settings.update(options)

        return Mettr(**settings)

    return build


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("METTR_SECRET_KEY", "METTR_PUBLIC_KEY", "METTR_ENDPOINT", "METTR_ENABLED", "METTR_PROXY_PATH"):
        monkeypatch.delenv(name, raising=False)
