"""
Base settings shared by every environment.

Environment-specific modules (dev, staging, production) import * from here and
override. Nothing secret lives in this file — everything sensitive is read from
the environment, and in production from Azure Key Vault (BUILD_PLAN §13.7).
"""

from pathlib import Path

import environ

# cps-assess/config/settings/base.py -> cps-assess/
BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env(
    DEBUG=(bool, False),
    ALLOWED_HOSTS=(list, []),
    CSRF_TRUSTED_ORIGINS=(list, []),
)

# Read .env if present. Never committed; .env.example documents the contract.
if (BASE_DIR / ".env").exists():
    env.read_env(str(BASE_DIR / ".env"))

SECRET_KEY = env("SECRET_KEY", default="dev-only-insecure-key-change-me")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env("ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env("CSRF_TRUSTED_ORIGINS")

# --------------------------------------------------------------------------
# Applications
# --------------------------------------------------------------------------

DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
]

THIRD_PARTY_APPS = [
    "django_htmx",
    "django_celery_beat",
    "django_celery_results",
    "mozilla_django_oidc",
]

# Order matters only for template/static resolution, but keeping it aligned
# with BUILD_PLAN §4 makes the layout easy to audit against the plan.
LOCAL_APPS = [
    "apps.core",
    "apps.accounts",
    "apps.audit",
    "apps.jurisdictions",
    "apps.taxonomy",
    "apps.customers",
    "apps.catalog",
    "apps.engagements",
    "apps.connections",
    "apps.collectors",
    "apps.evidence",
    "apps.scoring",
    "apps.findings",
    "apps.reporting",
    "apps.ai",
    "apps.analytics",
    "apps.usage",
    "apps.notifications",
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "apps.audit.middleware.AuditActorMiddleware",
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
                "apps.core.context_processors.platform_context",
            ],
        },
    },
]

# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------
# BUILD_PLAN §3 targets PostgreSQL 16 for JSONB evidence payloads and the §12
# dashboard aggregates. Local development currently runs SQLite; setting
# DATABASE_URL to a postgres:// DSN (and installing the `postgres` extra) is
# the only change required.

DATABASES = {
    "default": env.db_url(
        "DATABASE_URL",
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
    )
}
DATABASES["default"]["ATOMIC_REQUESTS"] = True

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# True when running on PostgreSQL. Several places (JSONB containment lookups,
# the materialised portfolio snapshot SQL) have a portable fallback for SQLite.
USING_POSTGRES = "postgresql" in DATABASES["default"]["ENGINE"]

# --------------------------------------------------------------------------
# Authentication
# --------------------------------------------------------------------------

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Entra ID SSO with a local password fallback for break-glass (BUILD_PLAN §9 Phase 0).
AUTHENTICATION_BACKENDS = [
    "apps.accounts.auth.CPSOIDCAuthenticationBackend",
    "django.contrib.auth.backends.ModelBackend",
]

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "analytics:dashboard"
LOGOUT_REDIRECT_URL = "accounts:login"

# mozilla-django-oidc against Entra ID. Blank in dev; the backend short-circuits
# when OIDC_RP_CLIENT_ID is unset so local password login still works.
OIDC_RP_CLIENT_ID = env("OIDC_RP_CLIENT_ID", default="")
OIDC_RP_CLIENT_SECRET = env("OIDC_RP_CLIENT_SECRET", default="")
OIDC_TENANT_ID = env("OIDC_TENANT_ID", default="")
_authority = f"https://login.microsoftonline.com/{OIDC_TENANT_ID or 'common'}"
OIDC_OP_AUTHORIZATION_ENDPOINT = f"{_authority}/oauth2/v2.0/authorize"
OIDC_OP_TOKEN_ENDPOINT = f"{_authority}/oauth2/v2.0/token"
OIDC_OP_USER_ENDPOINT = "https://graph.microsoft.com/oidc/userinfo"
OIDC_OP_JWKS_ENDPOINT = f"{_authority}/discovery/v2.0/keys"
OIDC_RP_SIGN_ALGO = "RS256"
OIDC_RP_SCOPES = "openid email profile"
# Account creation is delegated to the backend, which provisions only against an
# open Invitation and takes the role from it (BUILD_PLAN §5.1). This is not open
# self-registration — see apps/accounts/auth.py:create_user.
OIDC_CREATE_USER = True
OIDC_STORE_ID_TOKEN = True
OIDC_AUTHENTICATION_CALLBACK_URL = "oidc_authentication_callback"
# Re-validate against Entra every 15 minutes so a deactivated or disabled work
# account loses platform access without waiting for session expiry.
OIDC_RENEW_ID_TOKEN_EXPIRY_SECONDS = 15 * 60

# --------------------------------------------------------------------------
# Internationalisation
# --------------------------------------------------------------------------

LANGUAGE_CODE = "en-gb"
TIME_ZONE = env("TIME_ZONE", default="Africa/Nairobi")
USE_I18N = True
USE_TZ = True

# --------------------------------------------------------------------------
# Static and media
# --------------------------------------------------------------------------

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# --------------------------------------------------------------------------
# Celery
# --------------------------------------------------------------------------
# Two queues by design (BUILD_PLAN §9 Phase 0): the PowerShell sidecar runs on
# its own queue so a hung Connect-IPPSSession cannot block Graph collection.

CELERY_BROKER_URL = env("CELERY_BROKER_URL", default="redis://localhost:6379/0")
CELERY_RESULT_BACKEND = "django-db"
CELERY_CACHE_BACKEND = "django-cache"
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 60 * 60
CELERY_TASK_SOFT_TIME_LIMIT = 55 * 60
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_TASK_ROUTES = {
    "apps.collectors.tasks.run_powershell_collector": {"queue": "sidecar"},
    "apps.collectors.tasks.*": {"queue": "collectors"},
    "apps.reporting.tasks.*": {"queue": "reporting"},
    # Usage runs reduce collected payloads and render documents — reporting
    # work, not collection, and it must not sit behind a queue of API calls.
    "apps.usage.tasks.*": {"queue": "reporting"},
}

# --------------------------------------------------------------------------
# Platform configuration
# --------------------------------------------------------------------------

PLATFORM_NAME = "CPS Assess"
PLATFORM_ORG = "Cloud Productivity Solutions Limited"
PLATFORM_BASE_URL = env("PLATFORM_BASE_URL", default="http://localhost:8000")

# The single CPS multi-tenant Entra application (BUILD_PLAN §13.1). One app,
# one secret, one certificate — shared across every customer tenant.
CPS_APP_ID = env("CPS_APP_ID", default="")
CPS_APP_SECRET = env("CPS_APP_SECRET", default="")  # Key Vault in production
EXO_CERT_NAME = env("EXO_CERT_NAME", default="cps-assess-exo")

# Tier B certificate fallbacks, in descending order of acceptability. Key Vault
# (AZURE_KEY_VAULT_URL) is the production path; these exist so the compliance
# surface can be exercised before Key Vault is stood up, rather than leaving
# every Purview collector permanently red. See apps/collectors/auth.py.
EXO_CERT_PATH = env("EXO_CERT_PATH", default="")
EXO_CERT_PASSWORD = env("EXO_CERT_PASSWORD", default="")
EXO_CERT_THUMBPRINT = env("EXO_CERT_THUMBPRINT", default="")

AZURE_KEY_VAULT_URL = env("AZURE_KEY_VAULT_URL", default="")

# Consent link handling (BUILD_PLAN §13.4).
CONSENT_REQUEST_TTL_HOURS = env.int("CONSENT_REQUEST_TTL_HOURS", default=72)
CONSENT_REDIRECT_URI = env(
    "CONSENT_REDIRECT_URI", default=f"{PLATFORM_BASE_URL}/connections/consent/callback/"
)

# Raw collector responses are purged after this window (BUILD_PLAN §7).
RAW_PAYLOAD_RETENTION_DAYS = env.int("RAW_PAYLOAD_RETENTION_DAYS", default=90)

# Sign-in log queries are the slowest thing Graph exposes and cost one request
# per administrator. Sampling keeps a run to seconds rather than minutes; the
# payload records that it is a sample so no finding overstates its coverage.
PRIVILEGED_SIGNIN_SCAN_USERS = env.int("PRIVILEGED_SIGNIN_SCAN_USERS", default=10)

# Benchmarks are never shown below this sample size (BUILD_PLAN §12).
BENCHMARK_MIN_SAMPLE = 5

# A regulation unverified for longer than this appears on the staleness report
# (BUILD_PLAN §15).
REGULATION_STALE_DAYS = 120

# Scores at or above this are a pass; used by the jurisdiction overlay (§8).
PASS_THRESHOLD = 70

# AI narrative provider selection by env var, no code change (BUILD_PLAN §11).
AI_NARRATIVE_PROVIDER = env("AI_NARRATIVE_PROVIDER", default="null")
AZURE_AI_ENDPOINT = env("AZURE_AI_ENDPOINT", default="")
AZURE_AI_KEY = env("AZURE_AI_KEY", default="")
AZURE_AI_DEPLOYMENT = env("AZURE_AI_DEPLOYMENT", default="gpt-4o")
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY", default="")
ANTHROPIC_MODEL = env("ANTHROPIC_MODEL", default="claude-sonnet-5")

# LibreOffice headless, used to convert the generated .docx to PDF (§3).
LIBREOFFICE_BINARY = env("LIBREOFFICE_BINARY", default="soffice")

# PowerShell 7 sidecar (BUILD_PLAN §13.3).
PWSH_BINARY = env("PWSH_BINARY", default="pwsh")
PWSH_TIMEOUT_SECONDS = env.int("PWSH_TIMEOUT_SECONDS", default=900)

# --------------------------------------------------------------------------
# Email
# --------------------------------------------------------------------------

EMAIL_BACKEND = env("EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend")
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="no-reply@cps.co.ke")

MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"

# --------------------------------------------------------------------------
# Logging
# --------------------------------------------------------------------------

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {name} {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "verbose"},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django.db.backends": {"level": "WARNING", "handlers": ["console"], "propagate": False},
        "apps": {
            "level": env("LOG_LEVEL", default="INFO"),
            "handlers": ["console"],
            "propagate": False,
        },
    },
}
