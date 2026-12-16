"""Makes the current request available to services that audit deep in the stack.

Model-layer code (a ``ScoreOverride`` save, a Key Vault retrieval) needs the
acting user and IP, but threading a request through every service signature
would be noise. This keeps it in a context variable for the life of the request.
"""

import contextvars

_current_request = contextvars.ContextVar("current_request", default=None)


def get_current_request():
    return _current_request.get()


def get_current_user():
    request = _current_request.get()
    if request is None:
        return None
    user = getattr(request, "user", None)
    return user if (user is not None and user.is_authenticated) else None


class AuditActorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _current_request.set(request)
        try:
            return self.get_response(request)
        finally:
            _current_request.reset(token)
