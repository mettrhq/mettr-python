"""
mettr for Django. In settings:

    INSTALLED_APPS = [..., "mettr.django"]
    MIDDLEWARE = [..., "django.contrib.auth.middleware.AuthenticationMiddleware", "mettr.django.MettrMiddleware", ...]

and {% load mettr %}{% mettr_script %} in the base template's <head>.
"""

from mettr.django._client import get_mettr, reset_mettr, visitor
from mettr.django.middleware import MettrMiddleware

__all__ = ["MettrMiddleware", "get_mettr", "reset_mettr", "visitor"]
