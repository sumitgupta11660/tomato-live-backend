import os
from pathlib import Path
from urllib.parse import urlparse, unquote, parse_qs

BASE_DIR = Path(__file__).resolve().parent.parent
DEBUG = os.getenv("DEBUG", "false").lower() == "true"
SECRET_KEY = os.getenv("JWT_SECRET", "local-development-only-change-before-deploying")
ALLOWED_HOSTS = os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",")
if os.getenv("RENDER_EXTERNAL_HOSTNAME"):
    ALLOWED_HOSTS.append(os.environ["RENDER_EXTERNAL_HOSTNAME"])
INSTALLED_APPS = ["django.contrib.auth", "django.contrib.contenttypes", "rest_framework", "dispatch"]
MIDDLEWARE = ["django.middleware.security.SecurityMiddleware", "django.middleware.common.CommonMiddleware"]
ROOT_URLCONF = "tomato.urls"
WSGI_APPLICATION = "tomato.wsgi.application"
if os.getenv("DATABASE_URL"):
    url = urlparse(os.environ["DATABASE_URL"])
    if url.scheme not in ("postgres", "postgresql"):
        raise RuntimeError("DATABASE_URL must be a PostgreSQL URL")
    options = parse_qs(url.query)
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": unquote(url.path.lstrip("/")),
        "USER": unquote(url.username or ""),
        "PASSWORD": unquote(url.password or ""),
        "HOST": url.hostname,
        "PORT": url.port or 5432,
        "CONN_MAX_AGE": int(os.getenv("PG_CONN_MAX_AGE", "0")),
        "OPTIONS": {"sslmode": options["sslmode"][0]} if "sslmode" in options else {},
    }}
elif os.getenv("PGHOST"):
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("PGDATABASE", "tomato"),
        "USER": os.getenv("PGUSER", "tomato"),
        "PASSWORD": os.getenv("PGPASSWORD", ""),
        "HOST": os.environ["PGHOST"],
        "PORT": os.getenv("PGPORT", "5432"),
        "CONN_MAX_AGE": int(os.getenv("PG_CONN_MAX_AGE", "60")),
    }}
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3",
                            "NAME": os.getenv("SQLITE_PATH", str(BASE_DIR / "dev.sqlite3")),
                            "OPTIONS": {"timeout": 30}}}
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["dispatch.auth.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "EXCEPTION_HANDLER": "dispatch.errors.exception_handler",
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
}
USE_TZ = True
TIME_ZONE = "UTC"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
EVAL_ENABLED = os.getenv("EVAL_ENABLED", "false").lower() == "true"
PAYMENT_SECRET = os.getenv("PAYMENT_SECRET", "")
DISPATCH_RADIUS_KM = float(os.getenv("DISPATCH_RADIUS_KM", "8"))
OFFER_SECONDS = 30
OFFLINE_SECONDS = 60
JWT_ISSUER = "tomato-live"
if not DEBUG and os.getenv("ENVIRONMENT") == "production":
    if SECRET_KEY.startswith("local-development") or not PAYMENT_SECRET:
        raise RuntimeError("Production requires JWT_SECRET and PAYMENT_SECRET")
    if not (os.getenv("PGHOST") or os.getenv("DATABASE_URL")):
        raise RuntimeError("Production requires PostgreSQL")
