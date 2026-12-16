"""The ``record()`` helper. BUILD_PLAN §9 Phase 0."""

import logging
from typing import Any

from django.contrib.contenttypes.models import ContentType
from django.db import models

logger = logging.getLogger(__name__)

#: Keys scrubbed from metadata before it is written. Secrets must never reach
#: the audit log (BUILD_PLAN §13.7: "never logged, never rendered").
_REDACTED_KEYS = {
    "password",
    "password1",
    "password2",
    "secret",
    "client_secret",
    "token",
    "access_token",
    "id_token",
    "refresh_token",
    "api_key",
    "certificate",
    "private_key",
    "pfx",
    "csrfmiddlewaretoken",
}


def _scrub(value: Any) -> Any:
    """Redact secrets and coerce anything the JSON field cannot hold.

    Coercion matters: a caller passing a model instance or a Decimal should get
    an audit event with a degraded metadata value, not no audit event at all.
    """
    if isinstance(value, dict):
        return {
            str(k): ("[redacted]" if str(k).lower() in _REDACTED_KEYS else _scrub(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [_scrub(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _client_ip(request) -> str | None:
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR") or None


def record(
    *,
    action: str,
    actor=None,
    target: models.Model | None = None,
    request=None,
    metadata: dict | None = None,
) -> "models.Model | None":
    """Write one audit event.

    Never raises. An audit failure must not roll back the operation being
    audited — a lost log line is bad, a failed report approval because the log
    was unwritable is worse. Failures are logged at ERROR for alerting.
    """
    from .models import AuditEvent

    try:
        if actor is None and request is not None:
            candidate = getattr(request, "user", None)
            if candidate is not None and candidate.is_authenticated:
                actor = candidate

        event = AuditEvent(
            actor=actor,
            actor_label=str(actor) if actor else "",
            action=action,
            metadata=_scrub(metadata or {}),
            ip_address=_client_ip(request),
            user_agent=(request.META.get("HTTP_USER_AGENT", "")[:500] if request else ""),
        )
        if target is not None and target.pk is not None:
            event.target_type = ContentType.objects.get_for_model(target)
            event.target_id = str(target.pk)
            event.target_label = str(target)[:300]
        event.save()
        return event
    except Exception:  # pragma: no cover — defensive
        logger.exception("Failed to write audit event %s", action)
        return None
