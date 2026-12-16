from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse


def invitation_url(invitation) -> str:
    """The link mailed to an invitee.

    It carries no credential — the token only identifies the invitation for the
    landing page, and provisioning still requires a successful Microsoft sign-in
    with the invited address.
    """
    path = reverse("accounts:accept_invitation", args=[invitation.token])
    return f"{settings.PLATFORM_BASE_URL}{path}"


def send_invitation_email(invitation) -> None:
    context = {
        "invitation": invitation,
        "url": invitation_url(invitation),
        "platform_name": settings.PLATFORM_NAME,
        "org": settings.PLATFORM_ORG,
    }
    send_mail(
        subject=f"You have been invited to {settings.PLATFORM_NAME}",
        message=render_to_string("accounts/email/invitation.txt", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[invitation.email],
        fail_silently=False,
    )
