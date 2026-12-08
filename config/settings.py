"""
Settings for the department asset & purchase portal.

All environment-specific values come from a `.env` file (see `.env.example`),
so the same code runs on a laptop and on the college server.
"""
import sys
from datetime import timedelta
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DEBUG=(bool, False),
    ALLOWED_HOSTS=(list, []),
    CSRF_TRUSTED_ORIGINS=(list, []),
    SECURE_COOKIES=(bool, False),
    ALLOWED_EMAIL_DOMAINS=(list, []),
    BEHIND_PROXY=(bool, False),
    SERVE_BILLS_WITH_NGINX=(bool, False),
    STATIC_MANIFEST=(bool, False),
    SECURE_HSTS_SECONDS=(int, 0),
    BACKUP_KEEP_DAYS=(int, 14),
    SERVE_STATIC=(bool, False),
    DEMO_MODE=(bool, False),
    PORTAL_BASE_URL=(str, ""),
    PUBLIC_UNIT_PAGES=(bool, True),
    URL_PREFIX=(str, ""),
    GOOGLE_CLIENT_ID=(str, ""),
    GOOGLE_CLIENT_SECRET=(str, ""),
    GOOGLE_HOSTED_DOMAINS=(list, []),
    GOOGLE_REQUIRE_WORKSPACE=(bool, True),
    EMAIL_HOST=(str, ""),
    EMAIL_PORT=(int, 587),
    EMAIL_HOST_USER=(str, ""),
    EMAIL_HOST_PASSWORD=(str, ""),
    EMAIL_USE_TLS=(bool, True),
    EMAIL_USE_SSL=(bool, False),
    DEFAULT_FROM_EMAIL=(str, ""),
    WARRANTY_REMINDER_DAYS=(list, [60, 30, 7]),
    WARRANTY_DIGEST_TO=(list, []),
    BACKUP_EMAIL_TO=(list, []),
    ITEM_ADDED_EMAILS=(bool, True),
    ITEM_ADDED_NOTIFY_TO=(list, []),
    ACTIVITY_KEEP_DAYS=(int, 730),
    BACKUP_EMAIL_MAX_MB=(int, 18),
)
environ.Env.read_env(BASE_DIR / ".env")


def _path(value: str) -> Path:
    """Resolve a path from .env; relative paths are relative to the project."""
    p = Path(value)
    return p if p.is_absolute() else BASE_DIR / p


# --------------------------------------------------------------------------
# Core
# --------------------------------------------------------------------------
# Sub-path the portal is served under ("" = the root of the host name),
# e.g. URL_PREFIX=/assets for https://csisdata.bits-pilani.ac.in/assets
URL_PREFIX = env("URL_PREFIX").strip().rstrip("/")
if URL_PREFIX and not URL_PREFIX.startswith("/"):
    URL_PREFIX = "/" + URL_PREFIX
FORCE_SCRIPT_NAME = URL_PREFIX or None

SECRET_KEY = env("SECRET_KEY")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env("ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env("CSRF_TRUSTED_ORIGINS")

# Render sets RENDER_EXTERNAL_HOSTNAME (e.g. bits-csis-portal.onrender.com).
RENDER_HOST = env("RENDER_EXTERNAL_HOSTNAME", default="")
if RENDER_HOST:
    ALLOWED_HOSTS.append(RENDER_HOST)
    CSRF_TRUSTED_ORIGINS.append(f"https://{RENDER_HOST}")

# Demo deployments: shows a banner and the demo sign-in details, and lets
# `manage.py seed_demo` fill an empty database with sample data.
DEMO_MODE = env("DEMO_MODE")
# Address printed in QR labels, e.g. https://assets.csis.pilani.bits-pilani.ac.in
# (blank: the address the label sheet was opened from).
PORTAL_BASE_URL = env("PORTAL_BASE_URL")
# Anyone who scans a unit's QR label, signed in or not, sees its basic public
# card (no network details, cost or log). PUBLIC_UNIT_PAGES=False: sign-in first.
PUBLIC_UNIT_PAGES = env("PUBLIC_UNIT_PAGES")
# Set only while `manage.py build_static_site` renders the read-only GitHub Pages copy.
STATIC_PREVIEW = False
STATIC_PREVIEW_LIVE = ""

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party
    "axes",
    "simple_history",
    # Project apps
    "apps.core",
    "apps.accounts",
    "apps.catalog",
    "apps.purchases",
    "apps.administration",
    "apps.analytics",
    "apps.activity",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Serves /static/ itself where there's no Nginx (e.g. Render); see SERVE_STATIC.
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.accounts.middleware.ForcePasswordChangeMiddleware",
    # Records which user made each change in the change history.
    "simple_history.middleware.HistoryRequestMiddleware",
    # Must be last: turns a locked-out login into a "too many attempts" page.
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.portal",
            ],
        },
    },
]

# --------------------------------------------------------------------------
# Database: SQLite tuned for a small multi-user web app.
#   WAL            -> readers don't block the writer
#   busy_timeout   -> wait up to 5 s for a lock instead of failing at once
#   IMMEDIATE      -> take the write lock at the start of a transaction,
#                     avoiding "database is locked" errors mid-transaction
# --------------------------------------------------------------------------
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _path(env("DATABASE_PATH", default="db.sqlite3")),
        "OPTIONS": {
            "init_command": (
                "PRAGMA journal_mode=WAL;"
                "PRAGMA synchronous=NORMAL;"
                "PRAGMA busy_timeout=5000;"
                "PRAGMA foreign_keys=ON;"
            ),
            "transaction_mode": "IMMEDIATE",
        },
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --------------------------------------------------------------------------
# Authentication
# --------------------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"

# Argon2 first: new and changed passwords are hashed with it.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Order matters: axes checks for a lockout before the password is tested.
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "apps.accounts.backends.EmailOrUsernameBackend",
]

LOGIN_URL = "accounts:login"
CSRF_FAILURE_VIEW = "apps.core.views.csrf_failure"
LOGIN_REDIRECT_URL = "core:home"
LOGOUT_REDIRECT_URL = "accounts:login"

# Length of passwords generated for new users and resets (excluding dashes).
GENERATED_PASSWORD_LENGTH = 12

# ---- Login lockout (django-axes) ----------------------------------------
# 5 wrong passwords for the same account -> that account is locked for
# 15 minutes. Counted per account, not per IP, because the whole campus may
# share one public IP. A successful login resets the count.
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = timedelta(minutes=15)
AXES_LOCKOUT_PARAMETERS = ["username"]
AXES_USERNAME_CALLABLE = "apps.accounts.backends.axes_username"
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_TEMPLATE = "accounts/locked_out.html"

SILENCED_SYSTEM_CHECKS = [
    # axes suggests also keying on IP. We lock per account on purpose
    # (shared campus IP); changing browser/cookies can't bypass it.
    "axes.W006",
]

# Email domains allowed to hold accounts (lower-case). Empty list = any.
ALLOWED_EMAIL_DOMAINS = [d.strip().lower() for d in env("ALLOWED_EMAIL_DOMAINS") if d.strip()]

# --------------------------------------------------------------------------
# Email (warranty reminders). Without EMAIL_HOST, mail is printed to the log
# instead of sent, so nothing breaks before SMTP is set up.
# Test the settings with:  python manage.py sendtestemail you@pilani.bits-pilani.ac.in
# --------------------------------------------------------------------------
EMAIL_HOST = env("EMAIL_HOST").strip()
EMAIL_BACKEND = ("django.core.mail.backends.smtp.EmailBackend" if EMAIL_HOST
                 else "django.core.mail.backends.console.EmailBackend")
EMAIL_PORT = env("EMAIL_PORT")
EMAIL_HOST_USER = env("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD")
EMAIL_USE_SSL = env("EMAIL_USE_SSL")
EMAIL_USE_TLS = env("EMAIL_USE_TLS") and not EMAIL_USE_SSL
EMAIL_TIMEOUT = 30
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL") or (
    f"CSIS Asset Inventory <{EMAIL_HOST_USER}>" if EMAIL_HOST_USER else "asset-portal@localhost")
SERVER_EMAIL = DEFAULT_FROM_EMAIL
# Stages: a reminder this many days before a warranty ends (one email per stage).
WARRANTY_REMINDER_DAYS = sorted({int(d) for d in env("WARRANTY_REMINDER_DAYS") if str(d).strip()}, reverse=True)
# Who gets the department summary; empty = every active HoD.
WARRANTY_DIGEST_TO = [e.strip().lower() for e in env("WARRANTY_DIGEST_TO") if e.strip()]

# Email when items are added (apps/activity/notifications.py): to the owner
# (and whoever added them), and one notice to HoDs + Admins, or to
# ITEM_ADDED_NOTIFY_TO if set. Sent in the background through the outbox.
ITEM_ADDED_EMAILS = env("ITEM_ADDED_EMAILS")
ITEM_ADDED_NOTIFY_TO = [e.strip() for e in env("ITEM_ADDED_NOTIFY_TO") if e.strip()]
EMAIL_SEND_IN_BACKGROUND = "test" not in sys.argv     # tests send in the request
EMAIL_RETRY_HOURS = 48
# Sign-in records and sent-email records older than this are removed.
ACTIVITY_KEEP_DAYS = env("ACTIVITY_KEEP_DAYS")

# Weekly email backup (manage.py email_backup): Excel of all records plus a
# restorable database copy without passwords. Off while BACKUP_EMAIL_TO is empty.
# Gmail accepts 25 MB per email; attachments grow about a third when sent.
BACKUP_EMAIL_TO = [e.strip() for e in env("BACKUP_EMAIL_TO") if e.strip()]
BACKUP_EMAIL_MAX_MB = env("BACKUP_EMAIL_MAX_MB")

# Sign in with Google (apps/accounts/google.py). Off until both are set.
# Only existing, active portal users can sign in this way; the verified email
# must be in ALLOWED_EMAIL_DOMAINS and (by default) a Google Workspace account.
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID").strip()
GOOGLE_CLIENT_SECRET = env("GOOGLE_CLIENT_SECRET").strip()
GOOGLE_HOSTED_DOMAINS = [d.strip().lower() for d in env("GOOGLE_HOSTED_DOMAINS") if d.strip()]
GOOGLE_REQUIRE_WORKSPACE = env("GOOGLE_REQUIRE_WORKSPACE")

# --------------------------------------------------------------------------
# Localisation
# --------------------------------------------------------------------------
LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

# --------------------------------------------------------------------------
# Static & uploaded files
# --------------------------------------------------------------------------
STATIC_URL = "static/"
if URL_PREFIX:
    # Spelled out in full: a relative STATIC_URL gets the prefix only once a
    # request has set it, and WhiteNoise (Docker, Render) reads it at start-up.
    STATIC_URL = f"{URL_PREFIX}/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Production: file names get a content hash (app.3f2a1c.css) so browsers can
# cache them for a year and still pick up every change. Needs collectstatic.
STATIC_MANIFEST_ON = env("STATIC_MANIFEST")  # hashed file names; see the {% asset %} template tag
if env("STATIC_MANIFEST"):
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": (
            # WhiteNoise's version also writes compressed (.gz/.br) copies.
            "whitenoise.storage.CompressedManifestStaticFilesStorage" if env("SERVE_STATIC")
            else "django.contrib.staticfiles.storage.ManifestStaticFilesStorage")},
    }
# On the college server Nginx serves /static/, so WhiteNoise steps aside
# unless SERVE_STATIC is on. (WhiteNoise only acts on STATIC_URL anyway.)
WHITENOISE_AUTOREFRESH = DEBUG
if not env("SERVE_STATIC") and not DEBUG:
    MIDDLEWARE.remove("whitenoise.middleware.WhiteNoiseMiddleware")

# Bills are private: MEDIA_ROOT is never served directly. Files are sent
# through a permission-checked view. In production that view only checks
# permission and tells Nginx (X-Accel-Redirect) to send the file, which is
# faster than streaming it through Python.
MEDIA_ROOT = _path(env("MEDIA_ROOT", default="media"))
MEDIA_URL = "/media/"
SERVE_BILLS_WITH_NGINX = env("SERVE_BILLS_WITH_NGINX")
# Must match the `internal` location in the Nginx file (deploy/nginx/).
NGINX_PROTECTED_PREFIX = env("NGINX_PROTECTED_PREFIX", default=f"{URL_PREFIX}/protected-media/")

BACKUP_DIR = _path(env("BACKUP_DIR", default="backups"))
BACKUP_KEEP_DAYS = env("BACKUP_KEEP_DAYS")

# Reject request bodies larger than this (bulk uploads included).
# Largest file accepted per upload. Bills and log attachments (scanned PDFs,
# photos): MAX_UPLOAD_MB. Bulk-upload spreadsheets: BULK_UPLOAD_MAX_MB (a 10 MB
# .xlsx already holds far more rows than a bulk upload needs, and bigger ones
# take long to check). Nginx's client_max_body_size must be a little above the larger.
MAX_UPLOAD_MB = env.int("MAX_UPLOAD_MB", default=50)
BULK_UPLOAD_MAX_MB = env.int("BULK_UPLOAD_MAX_MB", default=10)
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024      # form fields other than files
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024       # larger files are streamed to a temp file, not kept in memory

# --------------------------------------------------------------------------
# Security
# --------------------------------------------------------------------------
SECURE_COOKIES = env("SECURE_COOKIES")
SESSION_COOKIE_SECURE = SECURE_COOKIES
CSRF_COOKIE_SECURE = SECURE_COOKIES
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_AGE = 60 * 60 * 8  # one working day

# --------------------------------------------------------------------------
# Running under a sub-path, e.g. https://csisdata.bits-pilani.ac.in/assets
# --------------------------------------------------------------------------
# Nginx passes requests for /assets/... to the portal with the prefix removed;
# URL_PREFIX=/assets (set near the top) makes every link, redirect and static
# file include it again.
# The portal's cookies are limited to that path and get their own names, so they
# never mix with other applications on the same host name.
if URL_PREFIX:
    _cookie = URL_PREFIX.strip("/").replace("/", "_")
    SESSION_COOKIE_PATH = CSRF_COOKIE_PATH = URL_PREFIX + "/"
    SESSION_COOKIE_NAME = f"{_cookie}_sessionid"
    CSRF_COOKIE_NAME = f"{_cookie}_csrftoken"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
if env("BEHIND_PROXY") or SECURE_COOKIES:
    # Nginx terminates HTTPS and tells Django the original scheme.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    # Real client IP for login-attempt logs (one proxy: Nginx).
    AXES_IPWARE_PROXY_COUNT = 1
    AXES_IPWARE_META_PRECEDENCE_ORDER = ["HTTP_X_FORWARDED_FOR", "REMOTE_ADDR"]
# Turn on only after HTTPS is confirmed working (browsers remember it).
SECURE_HSTS_SECONDS = env("SECURE_HSTS_SECONDS")
SECURE_HSTS_INCLUDE_SUBDOMAINS = False

# --------------------------------------------------------------------------
# Logging: console (captured by systemd's journal) + a rotating file.
# --------------------------------------------------------------------------
LOG_DIR = _path(env("LOG_DIR", default="logs"))
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "plain": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain"},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django.request": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "axes": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}
TESTING = len(sys.argv) > 1 and sys.argv[1] == "test"
if TESTING:
    # Many tests deliberately trigger refusals (403/404, lockouts, expired
    # tokens). Don't print each one; failures are still reported normally.
    LOGGING["root"]["level"] = "CRITICAL"
    for name in ("django.request", "axes"):
        LOGGING["loggers"][name]["level"] = "CRITICAL"
    LOGGING["loggers"]["django.security"] = {"handlers": ["console"], "level": "CRITICAL", "propagate": False}
    LOGGING["loggers"]["axes.handlers"] = {"handlers": ["console"], "level": "CRITICAL", "propagate": False}

if not DEBUG and not TESTING and env.bool("LOG_TO_FILE", default=True):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    LOGGING["handlers"]["file"] = {
        "class": "logging.handlers.RotatingFileHandler", "formatter": "plain",
        "filename": str(LOG_DIR / "portal.log"), "maxBytes": 5 * 1024 * 1024, "backupCount": 5,
    }
    for name in ("root",):
        LOGGING[name]["handlers"].append("file")
    for name in ("django.request", "axes"):
        LOGGING["loggers"][name]["handlers"].append("file")

# --------------------------------------------------------------------------
# Portal
# --------------------------------------------------------------------------
PORTAL_NAME = "CSIS Asset Inventory"
DEPARTMENT_NAME = env("DEPARTMENT_NAME", default="Department of Computer Science & Information Systems")
DEPARTMENT_SHORT = env("DEPARTMENT_SHORT", default="CSIS")
INSTITUTE_NAME = "BITS Pilani"
