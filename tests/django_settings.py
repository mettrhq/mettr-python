SECRET_KEY = "test"
DEBUG = False
ALLOWED_HOSTS = ["example.com", "testserver"]
ROOT_URLCONF = "tests.django_urls"
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "mettr.django",
]
MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "mettr.django.MettrMiddleware",
]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True}]
USE_TZ = True
METTR = {
    "SECRET_KEY": "sk_test",
    "PUBLIC_KEY": "pk_test",
    "FLUSH_INTERVAL": 0,
}
