from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from mettr import UrllibTransport


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers["Content-Length"])
        self.server.received = (self.path, self.rfile.read(length), self.headers["Authorization"])  # type: ignore[attr-defined]
        codes = {"/moved": 301, "/refused": 422}
        self.send_response(codes.get(self.path, 202))
        self.send_header("Location", "http://127.0.0.1:1/elsewhere")
        self.end_headers()

    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"/* script */")

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[str]:
    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    yield f"http://127.0.0.1:{httpd.server_address[1]}"

    httpd.shutdown()


def test_posts_with_its_headers(server: str) -> None:
    assert UrllibTransport().post(f"{server}/api", b'{"a":1}', {"Authorization": "Bearer sk"}, 2) == 202


def test_a_redirect_is_answered_never_followed(server: str) -> None:
    assert UrllibTransport().post(f"{server}/moved", b"{}", {}, 2) == 301


def test_a_refusal_is_its_status(server: str) -> None:
    assert UrllibTransport().post(f"{server}/refused", b"{}", {}, 2) == 422


def test_gets_a_text(server: str) -> None:
    assert UrllibTransport().get(f"{server}/script.js", 2) == (200, "/* script */")


def test_nothing_to_reach_is_zero() -> None:
    assert UrllibTransport().post("http://127.0.0.1:1/api", b"{}", {}, 0.5) == 0
    assert UrllibTransport().get("not a url", 0.5) == (0, "")
