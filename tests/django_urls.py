from django.contrib.auth import get_user_model, login
from django.http import HttpRequest, HttpResponse
from django.template import engines
from django.urls import path


def post(request: HttpRequest, pk: int) -> HttpResponse:
    return HttpResponse("post")


def boom(request: HttpRequest) -> HttpResponse:
    raise LookupError("secret")


def sign_in(request: HttpRequest) -> HttpResponse:
    login(request, get_user_model().objects.get(username="ada"))

    return HttpResponse("in")


def page(request: HttpRequest) -> HttpResponse:
    return HttpResponse(engines["django"].from_string("{% load mettr %}{% mettr_script %}").render())


async def later(request: HttpRequest) -> HttpResponse:
    return HttpResponse("async")


urlpatterns = [
    path("posts/<int:pk>/", post),
    path("boom/", boom),
    path("sign-in/", sign_in),
    path("page/", page),
    path("async/", later),
]
