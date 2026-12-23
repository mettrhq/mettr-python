"""Where Cloudflare says the visitor is, on a request it relayed."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote

from mettr._contract import PLACE_HEADER
from mettr._ip import placed_by_cloudflare

Place = dict[str, "str | float"]

#: The place's fields and Cloudflare's header for each.
_HEADERS = {
    "country": "CF-IPCountry",
    "region": "CF-Region",
    "region_code": "CF-Region-Code",
    "city": "CF-IPCity",
    "lat": "CF-IPLatitude",
    "lon": "CF-IPLongitude",
    "timezone": "CF-Timezone",
}


def _utf8(value: str | None) -> str | None:
    """A header as Cloudflare wrote it: UTF-8, which the frameworks read as Latin-1."""
    try:
        return value.encode("latin-1").decode("utf-8") if value else None
    except UnicodeError:
        return value


def _text(value: Any, length: int = 100) -> str | None:
    return value[:length] if isinstance(value, str) and value else None


def _degrees(value: Any, most: int) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    return number if abs(number) <= most else None


def _place(said: dict[str, Any]) -> Place | None:
    """
    What is known of the place, in the shape mettr takes: it refuses a batch
    with a field it cannot read, so anything odd is left out. "XX" is a
    country Cloudflare does not know, "T1" is Tor.
    """
    country = said.get("country")

    if not isinstance(country, str) or not re.fullmatch(r"[A-Z]{2}", country) or country == "XX":
        return None

    timezone = _text(said.get("timezone"), 64)
    place = {
        "country": country,
        "region": _text(said.get("region")),
        "region_code": _text(said.get("region_code"), 10),
        "city": _text(said.get("city")),
        "lat": _degrees(said.get("lat"), 90),
        "lon": _degrees(said.get("lon"), 180),
        "timezone": timezone if timezone and re.fullmatch(r"[A-Za-z0-9_+\-/]+", timezone) else None,
    }

    return {name: value for name, value in place.items() if value is not None}


def _from_worker(header: str | None) -> Place | None:
    try:
        said = json.loads(unquote(header or ""))
    except ValueError:
        return None

    return _place(said) if isinstance(said, dict) else None


def visitor_place(relay: str | None, header: Callable[[str], str | None]) -> Place | None:
    """
    The place, or None when Cloudflare says nothing (or did not relay the
    request) and mettr goes by the address. With METTR_WORKER=true a
    Cloudflare Worker in front of the app hands it on in Mettr-Place
    (withPlace of @mettr/cloudflare); otherwise it is in Cloudflare's own
    headers: the country, and the rest when the zone adds visitor location
    headers.
    """
    if not placed_by_cloudflare(relay, header("CF-Connecting-IP")):
        return None

    worker = os.environ.get("METTR_WORKER", "").lower() in ("1", "true", "yes", "on")
    place = _from_worker(header(PLACE_HEADER)) if worker else None

    return place or _place({field: _utf8(header(name)) for field, name in _HEADERS.items()})
