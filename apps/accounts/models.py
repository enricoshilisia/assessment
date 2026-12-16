"""CPS staff accounts, roles and invitations. BUILD_PLAN §5.1."""

import secrets
from datetime import timedelta

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStampedModel


class Role(models.TextChoices):
    PLATFORM_ADMIN = "platform_admin", "Platform administrator"
    PRACTICE_LEAD = "practice_lead", "Practice lead"
    CONSULTANT = "consultant", "Consultant"
    ANALYST = "analyst", "Analyst"
    VIEWER = "viewer", "Viewer"


#: The BUILD_PLAN §5.1 permission matrix, expressed once.
#:
#: Kept as data rather than a tangle of ``if role ==`` checks so that the matrix
#: in the plan and the behaviour of the code can be diffed by eye.
CAPABILITIES: dict[str, set[str]] = {
    "invite_users": {Role.PLATFORM_ADMIN},
    "deactivate_users": {Role.PLATFORM_ADMIN},
    "author_frameworks": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD},
    "publish_frameworks": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD},
    "create_customer": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD, Role.CONSULTANT},
    # Deliberately narrower than create. Deleting a customer destroys their
    # engagements, collection runs and findings — evidence a report may cite.
    # Not in the §5.1 matrix, which has no delete row at all; scoped to the two
    # roles that already carry irreversible responsibilities.
    "delete_customer": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD},
    "create_engagement": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD, Role.CONSULTANT},
    "connect_tenant": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD, Role.CONSULTANT},
    "manage_credentials": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD},
    "run_collection": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD, Role.CONSULTANT},
    "enter_assertions": {
        Role.PLATFORM_ADMIN,
        Role.PRACTICE_LEAD,
        Role.CONSULTANT,
        Role.ANALYST,
    },
    "override_score": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD, Role.CONSULTANT},
    "generate_report": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD, Role.CONSULTANT},
    "approve_report": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD},
    "share_externally": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD},
    "view_dashboard": {
        Role.PLATFORM_ADMIN,
        Role.PRACTICE_LEAD,
        Role.CONSULTANT,
        Role.ANALYST,
        Role.VIEWER,
    },
    "read_audit_log": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD},
    # Not in the printed matrix, but implied by "a consultant ... edits only
    # engagements they are assigned to" — leads and admins are not so limited.
    "edit_any_engagement": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD},
    "dismiss_latent_finding": {Role.PLATFORM_ADMIN, Role.PRACTICE_LEAD, Role.CONSULTANT},
}


class User(AbstractUser):
    role = models.CharField(max_length=32, choices=Role.choices, default=Role.CONSULTANT)
    job_title = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    signature_block = models.TextField(
        blank=True, help_text="Rendered beneath the consultant's name in issued reports."
    )
    entra_object_id = models.CharField(max_length=64, blank=True, db_index=True)

    class Meta:
        ordering = ["last_name", "first_name", "username"]

    def __str__(self):
        return self.full_name or self.username

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    def can(self, capability: str) -> bool:
        """Whether this user's role grants ``capability``.

        Superusers pass everything — they are the break-glass path, and the
        audit log records what they did with it.
        """
        if not self.is_active:
            return False
        if self.is_superuser:
            return True
        allowed = CAPABILITIES.get(capability)
        if allowed is None:
            raise ValueError(f"Unknown capability: {capability!r}")
        return self.role in allowed

    @property
    def capabilities(self) -> set[str]:
        """Every capability this user holds — used to drive template navigation."""
        return {name for name in CAPABILITIES if self.can(name)}


def _default_expiry():
    return timezone.now() + timedelta(days=7)


class Invitation(TimeStampedModel):
    """Staff join by invitation only; OIDC_CREATE_USER is False for this reason."""

    email = models.EmailField()
    role = models.CharField(max_length=32, choices=Role.choices, default=Role.CONSULTANT)
    token = models.CharField(max_length=64, unique=True, db_index=True)
    invited_by = models.ForeignKey(
        "accounts.User",
        on_delete=models.PROTECT,
        related_name="sent_invitations",
    )
    expires_at = models.DateTimeField(default=_default_expiry)
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_user = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accepted_invitation",
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["email", "accepted_at"])]

    def __str__(self):
        return f"{self.email} ({self.get_role_display()})"

    def save(self, *args, **kwargs):
        if not self.token:
            self.token = secrets.token_urlsafe(32)
        super().save(*args, **kwargs)

    @property
    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at

    @property
    def is_usable(self) -> bool:
        return self.accepted_at is None and not self.is_expired

    def accept(self, user: "User") -> None:
        self.accepted_at = timezone.now()
        self.accepted_user = user
        self.save(update_fields=["accepted_at", "accepted_user", "updated_at"])
