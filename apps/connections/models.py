"""How the platform reaches a customer tenant. BUILD_PLAN §5.3, §13.

Note what is absent from this module: no client_secret, no per-tenant client_id,
nothing encrypted per customer. CPS registers ONE multi-tenant Entra application
and customers grant admin consent to it by link. The only CPS-held secrets are
the one app secret and the one certificate, both in Key Vault, both shared
across every customer (§5.3).
"""

import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import AuthTier, TimeStampedModel


class TenantConsent(TimeStampedModel):
    """Records that a customer granted admin consent to the CPS multi-tenant app."""

    tenant = models.ForeignKey(
        "customers.CustomerTenant", on_delete=models.CASCADE, related_name="consents"
    )
    # Returned by the consent callback. Must match the tenant on the engagement
    # record — see ConsentRequest.validate_callback (§13.4).
    tenant_guid = models.CharField(max_length=36, db_index=True)
    consented_by = models.CharField(
        max_length=253, blank=True, help_text="UPN of the granting admin, if returned."
    )
    consented_at = models.DateTimeField(default=timezone.now)
    granted_scopes = models.JSONField(default=list, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="requested_consents"
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-consented_at"]
        indexes = [models.Index(fields=["tenant", "is_active"])]

    def __str__(self):
        return f"Consent for {self.tenant} ({'active' if self.is_active else 'revoked'})"

    def revoke(self, reason: str = "") -> None:
        """Mark consent withdrawn on the CPS side.

        The customer can also revoke unilaterally by deleting the enterprise
        application in their own tenant (§13.1) — that takes effect immediately
        regardless of this flag, which is exactly the point.
        """
        self.is_active = False
        self.revoked_at = timezone.now()
        self.save(update_fields=["is_active", "revoked_at", "updated_at"])


class ConsentRequest(TimeStampedModel):
    """A signed, single-use state token binding a consent link to an engagement."""

    engagement = models.ForeignKey(
        "engagements.Engagement", on_delete=models.CASCADE, related_name="consent_requests"
    )
    tenant = models.ForeignKey(
        "customers.CustomerTenant", on_delete=models.CASCADE, related_name="consent_requests"
    )
    state_token = models.CharField(max_length=64, unique=True, db_index=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="consent_requests"
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Consent request for {self.tenant} ({self.state_token[:8]}…)"

    def save(self, *args, **kwargs):
        if not self.state_token:
            self.state_token = secrets.token_urlsafe(32)
        if not self.expires_at:
            self.expires_at = timezone.now() + timedelta(hours=settings.CONSENT_REQUEST_TTL_HOURS)
        super().save(*args, **kwargs)

    @property
    def is_usable(self) -> bool:
        return self.used_at is None and timezone.now() < self.expires_at

    def mark_used(self) -> None:
        self.used_at = timezone.now()
        self.save(update_fields=["used_at", "updated_at"])


class DelegatedSession(TimeStampedModel):
    """Tier C only. The token lives in Redis; this row is metadata for audit (§5.3)."""

    tenant = models.ForeignKey(
        "customers.CustomerTenant", on_delete=models.CASCADE, related_name="delegated_sessions"
    )
    service = models.CharField(max_length=60)  # "power_platform"
    signed_in_as = models.CharField(max_length=253, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="delegated_sessions"
    )

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.service} session for {self.tenant}"

    @property
    def is_live(self) -> bool:
        return timezone.now() < self.expires_at

    @property
    def redis_key(self) -> str:
        return f"delegated_token:{self.tenant.tenant_id}:{self.service}"


class ConnectionHealth(models.Model):
    """One probe result. BUILD_PLAN §5.3, §13.6.

    Pre-flight health checking is a first-class feature: it turns the most
    common field problem — discovering mid-session that the service principal
    lacks a directory role — into a check done days before the meeting.
    """

    tenant = models.ForeignKey(
        "customers.CustomerTenant", on_delete=models.CASCADE, related_name="health_checks"
    )
    auth_tier = models.CharField(max_length=1, choices=AuthTier.choices)
    service = models.CharField(max_length=60)  # "graph", "azure_arm", "exchange_compliance"
    is_reachable = models.BooleanField(default=False)
    missing_scopes = models.JSONField(default=list, blank=True)
    missing_roles = models.JSONField(default=list, blank=True)
    remediation = models.TextField(
        blank=True, help_text="Pre-filled command the customer can run to fix this."
    )
    message = models.TextField(blank=True)
    collectors_ready = models.PositiveIntegerField(default=0)
    collectors_blocked = models.PositiveIntegerField(default=0)
    checked_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-checked_at", "auth_tier"]
        indexes = [models.Index(fields=["tenant", "-checked_at"])]
        verbose_name_plural = "connection health checks"

    def __str__(self):
        state = "OK" if self.is_reachable else "FAIL"
        return f"Tier {self.auth_tier.upper()} {self.service}: {state}"
