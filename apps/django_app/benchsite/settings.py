# Minimal settings: no database, no sessions, no admin. The benchmark only needs routing.
SECRET_KEY = "benchmark-only-not-secret"
DEBUG = False
ALLOWED_HOSTS = ["*"]
INSTALLED_APPS = []
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]
DATABASES = {}
USE_TZ = True
# The urls module (async or threads) is chosen per Variant in compose.yaml.
import os  # noqa: E402

ROOT_URLCONF = os.environ.get("DJANGO_URLCONF", "benchsite.urls_async")
