"""Canonical host redirect.

Entra matches redirect URIs by exact string, and mozilla-django-oidc builds the
redirect from whatever host the browser used. So reaching the console on
127.0.0.1 when localhost is registered produces AADSTS50011 — a confusing error
that looks like broken configuration but is only a hostname difference.

Redirecting to the canonical host up front means either address works, bookmarks
keep working, and there is one registered redirect URI rather than several.
"""

from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpResponsePermanentRedirect


class CanonicalHostRedirectMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

        parsed = urlsplit(settings.PLATFORM_BASE_URL)
        self.canonical_host = parsed.netloc
        self.canonical_scheme = parsed.scheme or "http"

        # Hosts that are the same machine by another name. Anything else is
        # left alone — a tunnel or a real deployment must not be rewritten.
        self.aliases = {"127.0.0.1", "[::1]", "::1"}
        if ":" in self.canonical_host:
            port = self.canonical_host.rsplit(":", 1)[1]
            self.aliases |= {f"127.0.0.1:{port}", f"[::1]:{port}"}

    def __call__(self, request):
        host = request.get_host()
        if self.canonical_host and host in self.aliases and host != self.canonical_host:
            return HttpResponsePermanentRedirect(
                f"{self.canonical_scheme}://{self.canonical_host}{request.get_full_path()}"
            )
        return self.get_response(request)
