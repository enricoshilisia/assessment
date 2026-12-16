"""Sign-in and sign-out land in the audit log. Phase 0 exit criteria."""

from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver

from apps.audit.services import record


@receiver(user_logged_in)
def log_sign_in(sender, request, user, **kwargs):
    record(actor=user, action="user.signed_in", target=user, request=request)


@receiver(user_logged_out)
def log_sign_out(sender, request, user, **kwargs):
    if user is not None:
        record(actor=user, action="user.signed_out", target=user, request=request)


@receiver(user_login_failed)
def log_sign_in_failed(sender, credentials, request=None, **kwargs):
    # Never record the submitted password, only the identifier attempted.
    record(
        actor=None,
        action="user.sign_in_failed",
        request=request,
        metadata={"username": credentials.get("username", "")},
    )
