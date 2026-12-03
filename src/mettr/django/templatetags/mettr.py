from __future__ import annotations

from django import template
from django.utils.safestring import SafeString, mark_safe

from mettr.django._client import get_mettr

register = template.Library()


@register.simple_tag
def mettr_script() -> SafeString:
    """{% load mettr %}{% mettr_script %}: the script tag, or nothing while mettr is off."""
    return mark_safe(get_mettr().script_tag())  # noqa: S308 (built and escaped by the client)
