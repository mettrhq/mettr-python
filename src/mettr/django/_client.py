from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.exceptions import DisallowedHost
from django.core.signals import setting_changed
from django.dispatch import receiver
from django.http import HttpRequest

from mettr._client import Mettr, Visitor
from mettr._ip import forwarded_for, visitor_ip
from mettr._place import visitor_place

_client: Mettr | None = None


def _settings() -> dict[str, Any]:
    configured: dict[str, Any] = dict(getattr(settings, "METTR", {}))

    return {key.lower(): value for key, value in configured.items()}


def get_mettr() -> Mettr:
    """
    The site's client, from settings.METTR (SECRET_KEY, PUBLIC_KEY, ENABLED,
    PROXY_PATH, IGNORE...; the environment's METTR_* otherwise). Off while
    DEBUG is on, unless ENABLED (or METTR_ENABLED) says otherwise.
    """
    global _client

    if _client is None:
        options = {
            key: value
            for key, value in _settings().items()
            if key not in ("trust_forwarded", "staff", "track_logins", "track_signups")
        }

        if "enabled" not in options and settings.DEBUG:
            options["enabled"] = False

        _client = Mettr(**options)

    return _client


def reset_mettr() -> None:
    """Forgets the client, so the next one reads settings afresh."""
    global _client
    _client = None


@receiver(setting_changed)
def _setting_changed(setting: str, **_: Any) -> None:
    if setting in ("METTR", "DEBUG"):
        reset_mettr()


def option(name: str, default: bool) -> bool:
    return bool(_settings().get(name, default))


def visitor(request: HttpRequest, user: Any = None) -> Visitor:
    """
    The visitor as the request shows them: its URL, the address (behind
    Cloudflare its visitor's; X-Forwarded-For's first with TRUST_FORWARDED,
    for an app behind its own proxy), browser and signed-in user. Staff
    (user.is_staff) send nothing, unless settings.METTR["STAFF"] is False.
    """
    meta = request.META
    relay = (forwarded_for(meta.get("HTTP_X_FORWARDED_FOR")) if option("trust_forwarded", False) else None) or meta.get(
        "REMOTE_ADDR"
    )

    try:
        url = request.build_absolute_uri()
    except DisallowedHost:
        # A host the site does not serve (a scanner's): the path alone.
        url = request.get_full_path()

    user = user if user is not None else getattr(request, "_cached_user", None) or getattr(request, "user", None)
    signed_in = user is not None and bool(getattr(user, "is_authenticated", False))

    return Visitor(
        url=url,
        ip=visitor_ip(relay, meta.get("HTTP_CF_CONNECTING_IP")),
        user_agent=meta.get("HTTP_USER_AGENT") or None,
        user_id=str(user.pk) if signed_in else None,
        staff=signed_in and option("staff", True) and bool(getattr(user, "is_staff", False)),
        referrer=meta.get("HTTP_REFERER"),
        place=visitor_place(relay, request.headers.get),
    )
