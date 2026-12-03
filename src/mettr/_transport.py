"""HTTP for the client, on the standard library: no dependency to clash with the app's."""

from __future__ import annotations

import urllib.error
import urllib.request
from typing import Protocol


class Transport(Protocol):
    def post(self, url: str, body: bytes, headers: dict[str, str], timeout: float) -> int:
        """POST a body; the status mettr answered, or 0 when it could not be reached."""

    def get(self, url: str, timeout: float) -> tuple[int, str]:
        """GET a text; its status and body, or (0, "") when it could not be reached."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # The key stays with mettr: a redirect is answered as its own status, never followed.
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


class UrllibTransport:
    """TLS verified (urllib's default context), no redirects, a timeout on every call."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(_NoRedirect)

    def post(self, url: str, body: bytes, headers: dict[str, str], timeout: float) -> int:
        return self._open(url, "POST", body, headers, timeout)[0]

    def get(self, url: str, timeout: float) -> tuple[int, str]:
        return self._open(url, "GET", None, {}, timeout)

    def _open(
        self, url: str, method: str, body: bytes | None, headers: dict[str, str], timeout: float
    ) -> tuple[int, str]:
        try:
            # Built inside: a malformed endpoint is a failure, never an exception in the app.
            request = urllib.request.Request(url, data=body, headers=headers, method=method)  # noqa: S310 (https by default)

            with self._opener.open(request, timeout=timeout) as response:
                return int(response.status), response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            return int(error.code), ""
        except (OSError, ValueError):
            return 0, ""
