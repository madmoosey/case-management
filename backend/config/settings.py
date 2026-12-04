"""Settings for the case management service: one configuration, for running
on your own machine.

This is a local MVP. DEBUG is on, the secret key is a constant, and users are
identified by a header with no password (see cases/authentication.py). None of
that is safe on a network; README.md lists what a deployment would need.
"""

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = True
SECRET_KEY = "local-only-not-a-secret"
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "accounts",
    "rules_engine",
    "cases",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "cases.middleware.MaxBodySizeMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

AUTH_USER_MODEL = "accounts.User"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # Project-wide templates; holds the admin's colour theme.
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# SQLite by default: nothing to install. Setting POSTGRES_HOST switches to a
# local PostgreSQL instead, which is only needed for the parallel-write test
# and for benchmarking at scale (see SCALABILITY.md).
if os.environ.get("POSTGRES_HOST"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "HOST": os.environ["POSTGRES_HOST"],
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
            "NAME": os.environ.get("POSTGRES_DB", "postgres"),
            "USER": os.environ.get("POSTGRES_USER", "postgres"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            # The Docker image points this at a volume; otherwise it sits here.
            "NAME": os.environ.get("DJANGO_DB_PATH") or BASE_DIR / "db.sqlite3",
        }
    }

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# With Redis, a workflow rule change made in the admin is announced to every
# server process and applied within milliseconds (rules_engine/broadcast.py).
# Unset, or if Redis is down, processes fall back to the timed refresh below.
REDIS_URL = os.environ.get("REDIS_URL")

# How long a server process may keep using its in-memory copy of the workflow
# rules before re-reading them regardless: the upper bound on how stale the
# rules can be when no announcement arrives (see rules_engine/workflow.py).
WORKFLOW_REFRESH_SECONDS = 15

# The API accepts small JSON documents only; anything larger is refused unread.
MAX_REQUEST_BODY_BYTES = 256 * 1024

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["cases.authentication.DemoHeaderAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "EXCEPTION_HANDLER": "cases.api_errors.exception_handler",
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
    # A ceiling per user, so one runaway client cannot starve everyone else.
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.UserRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"user": "600/min"},
}

if sys.argv[1:2] == ["test"]:
    # Tests decide for themselves when the rules are re-read; an announcement
    # arriving from a background thread would make query counts unpredictable.
    REDIS_URL = None

if sys.argv[1:2] in (["test"], ["benchmark"]):
    # Both send far more requests as one user than a person would.
    REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]["user"] = None
