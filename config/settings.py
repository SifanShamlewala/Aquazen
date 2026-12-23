"""Aquazen settings. Everything runs inside Django + SQLite (no external APIs)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get("AQUAZEN_SECRET_KEY", "dev-only-insecure-key-change-before-production")
DEBUG = os.environ.get("AQUAZEN_DEBUG", "1") == "1"
ALLOWED_HOSTS = os.environ.get("AQUAZEN_ALLOWED_HOSTS", "*" if DEBUG else "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    # NOTE: django.contrib.admin is intentionally NOT installed (custom admin panel).
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core",
    "accounts",
    "audit",
    "notifications",
    "masters",
    "customers",
    "inventory",
    "billing",
    "machines",
    "sales",
    "service.apps.ServiceConfig",
    "maintenance.apps.MaintenanceConfig",
    "portal",
    "reports",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "core.context_processors.app_context",
    ]},
}]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {"default": {
    "ENGINE": "django.db.backends.sqlite3",
    "NAME": BASE_DIR / "db.sqlite3",
    # IMMEDIATE takes the write lock at transaction start -> safe stock/number updates on SQLite.
    "OPTIONS": {"timeout": 20, "transaction_mode": "IMMEDIATE"},
}}

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["accounts.backends.IdentifierBackend"]
AUTH_PASSWORD_VALIDATORS = []  # Aquazen rules enforced in core.validators.password_errors (min 9, letters+digits)
LOGIN_URL = "accounts:login"

LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"            # public assets only (logo, product images)
PRIVATE_ROOT = BASE_DIR / "private_media"  # invoices, service photos: served only via permission-checked views

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Sessions / cookies / CSRF
SESSION_COOKIE_AGE = 60 * 60 * 8
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

# Email: console by default. Real SMTP is configured from Business Settings (see notifications.services).
EMAIL_BACKEND = os.environ.get("AQUAZEN_EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
DEFAULT_FROM_EMAIL = "Aquazen <no-reply@aquazen.local>"

# Aquazen security knobs
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15
IP_FAIL_LIMIT = 15
OTP_VALID_MINUTES = 10
OTP_MAX_ATTEMPTS = 5
OTP_MAX_PER_HOUR = 3
OTP_RESEND_COOLDOWN_SECONDS = 60

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

LOGGING = {  # never log passwords/OTPs
    "version": 1, "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
}

import sys
if "test" in sys.argv:  # fast hashing for the test suite only
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
