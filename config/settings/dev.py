"""Local development settings."""

from .base import *  # noqa: F403
from .base import CSRF_TRUSTED_ORIGINS, INSTALLED_APPS, MIDDLEWARE, env

DEBUG = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]", "testserver"]

# --------------------------------------------------------------------------
# Running behind an HTTPS tunnel (ngrok)
# --------------------------------------------------------------------------
# Entra requires an https redirect URI for anything that is not literally
# localhost, and the customer consent callback must be reachable from the
# customer's own browser — so a tunnel is required to exercise that flow at all.
#
# Set TUNNEL_HOST to the forwarding host, e.g. "abc123.ngrok-free.app".

TUNNEL_HOST = env("TUNNEL_HOST", default="")

if TUNNEL_HOST:
    ALLOWED_HOSTS += [TUNNEL_HOST, f".{TUNNEL_HOST}"]
    # Appended, not replaced: the console stays reachable on localhost while the
    # tunnel is up, and a replaced list would 403 every form posted locally.
    CSRF_TRUSTED_ORIGINS = [
        *CSRF_TRUSTED_ORIGINS,
        f"https://{TUNNEL_HOST}",
        "http://localhost:8000",
    ]
    # ngrok terminates TLS and forwards plain HTTP. Without this Django builds
    # http:// absolute URIs, mozilla-django-oidc sends an http redirect_uri,
    # and Entra rejects the sign-in with a redirect URI mismatch.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = True

INSTALLED_APPS = [*INSTALLED_APPS, "debug_toolbar"]

# WhiteNoise serves from STATIC_ROOT, so once collectstatic has run it shadows
# the live files in static/ — a rebuilt CSS bundle silently keeps serving the
# stale collected copy. Django's own staticfiles app reads STATICFILES_DIRS
# directly, which is what development wants.
MIDDLEWARE = [
    "debug_toolbar.middleware.DebugToolbarMiddleware",
    # Must run before anything builds an absolute URL, so the OIDC redirect_uri
    # is always the registered one regardless of how the console was reached.
    "apps.core.middleware.CanonicalHostRedirectMiddleware",
    *[m for m in MIDDLEWARE if "whitenoise" not in m.lower()],
]
INTERNAL_IPS = ["127.0.0.1"]


def _show_toolbar(request):
    """Read DEBUG at call time, not import time.

    The test runner forces DEBUG=False, which also stops config/urls.py
    registering the toolbar's own routes. A callback closing over the
    module-level DEBUG would still return True and every page would then fail
    reversing the 'djdt' namespace.
    """
    from django.conf import settings

    return settings.DEBUG


DEBUG_TOOLBAR_CONFIG = {"SHOW_TOOLBAR_CALLBACK": _show_toolbar}

# Manifest static storage requires collectstatic; unhelpful in dev.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# Run Celery tasks inline unless a broker is explicitly configured, so the app
# is usable without Redis running.
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=True)
CELERY_TASK_EAGER_PROPAGATES = True
# Without a broker, long tasks (collection, health checks, reports) run on a
# background thread rather than inside the request, so the page returns at
# once and no tunnel times out. See apps/core/dispatch.py.
TASKS_IN_BACKGROUND_THREAD = env.bool(
    "TASKS_IN_BACKGROUND_THREAD", default=CELERY_TASK_ALWAYS_EAGER
)
