from __future__ import annotations

from typing import Any

from django.apps import AppConfig
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in
from django.db.models.signals import post_save
from django.http import HttpRequest

from mettr.django._client import get_mettr, option, visitor


class MettrConfig(AppConfig):
    """Sign-ins and sign-ups, as events of the user (TRACK_LOGINS, TRACK_SIGNUPS)."""

    name = "mettr.django"
    label = "mettr"
    verbose_name = "mettr"

    def ready(self) -> None:
        user_logged_in.connect(_logged_in, dispatch_uid="mettr.login")
        post_save.connect(_saved, sender=get_user_model(), dispatch_uid="mettr.signup")


def _logged_in(sender: Any, request: HttpRequest | None, user: Any, **_: Any) -> None:
    if option("track_logins", True):
        seen = visitor(request, user) if request is not None else None
        get_mettr().event("login", None, seen)


def _saved(sender: Any, instance: Any, created: bool, **_: Any) -> None:
    # A user made by the app (a sign-up form, an admin): the event is the new user's.
    if created and option("track_signups", True):
        get_mettr().record({"type": "event", "name": "signup", "user_id": str(instance.pk)})
