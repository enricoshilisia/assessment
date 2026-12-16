"""Entra ID SSO for CPS staff. BUILD_PLAN §3, §9 Phase 0.

Staff sign in with their CPS work accounts via Microsoft. There are no
platform passwords: an account is provisioned only when the signing-in identity
matches an open invitation, and the role comes from that invitation.

Local password authentication survives solely as the break-glass path for
superusers created with ``manage.py createsuperuser`` — used when the Entra
tenant is unreachable. Every use lands in the audit log.
"""

import logging

from django.conf import settings
from django.utils import timezone
from mozilla_django_oidc.auth import OIDCAuthenticationBackend

logger = logging.getLogger(__name__)


class CPSOIDCAuthenticationBackend(OIDCAuthenticationBackend):
    """Match an Entra identity to an invited user, or refuse."""

    def authenticate(self, request, **kwargs):
        # Without a configured client ID there is no OIDC to attempt; returning
        # None lets ModelBackend handle the break-glass path cleanly.
        if not settings.OIDC_RP_CLIENT_ID:
            return None
        return super().authenticate(request, **kwargs)

    # -- identity matching --------------------------------------------------

    @staticmethod
    def _claim_email(claims) -> str:
        return (
            claims.get("email") or claims.get("preferred_username") or claims.get("upn") or ""
        ).lower()

    def filter_users_by_claims(self, claims):
        """Prefer the immutable object ID; fall back to email on first sign-in."""
        model = self.UserModel
        oid = claims.get("oid") or claims.get("sub")
        if oid:
            matched = model.objects.filter(entra_object_id=oid)
            if matched.exists():
                return matched

        email = self._claim_email(claims)
        if not email:
            return model.objects.none()
        return model.objects.filter(email__iexact=email)

    # -- provisioning -------------------------------------------------------

    def create_user(self, claims):
        """Provision only against an open invitation (BUILD_PLAN §5.1).

        This is the sole account-creation path. Without it, any identity in a
        federated tenant could obtain an account; with it, a Platform Admin has
        explicitly named the address and chosen the role beforehand.
        """
        from .models import Invitation

        email = self._claim_email(claims)
        if not email:
            logger.warning("OIDC sign-in refused: token carried no usable email claim.")
            return None

        invitation = (
            Invitation.objects.filter(
                email__iexact=email,
                accepted_at__isnull=True,
                expires_at__gt=timezone.now(),
            )
            .order_by("-created_at")
            .first()
        )
        if invitation is None:
            logger.warning("OIDC sign-in refused for %s — no open invitation on record.", email)
            return None

        user = self.UserModel.objects.create(
            username=email,
            email=email,
            role=invitation.role,
            first_name=claims.get("given_name", ""),
            last_name=claims.get("family_name", ""),
            job_title=claims.get("jobTitle", ""),
            entra_object_id=claims.get("oid") or claims.get("sub") or "",
        )
        # SSO-only account: no usable local password.
        user.set_unusable_password()
        user.save(update_fields=["password"])

        invitation.accept(user)
        logger.info("Provisioned %s as %s from invitation %s", email, user.role, invitation.pk)
        return user

    def update_user(self, user, claims):
        """Bind the Entra object ID on first SSO sign-in and refresh the name."""
        changed = []
        oid = claims.get("oid") or claims.get("sub")
        if oid and user.entra_object_id != oid:
            user.entra_object_id = oid
            changed.append("entra_object_id")
        if claims.get("given_name") and user.first_name != claims["given_name"]:
            user.first_name = claims["given_name"]
            changed.append("first_name")
        if claims.get("family_name") and user.last_name != claims["family_name"]:
            user.last_name = claims["family_name"]
            changed.append("last_name")
        if changed:
            user.save(update_fields=changed)
        return user

    def verify_claims(self, claims):
        if not super().verify_claims(claims):
            return False
        # A user deactivated in the platform must not regain access through SSO.
        users = self.filter_users_by_claims(claims)
        return not users.exists() or users.filter(is_active=True).exists()
