"""Consent link generation and callback validation. BUILD_PLAN §13.4."""

from __future__ import annotations

import logging
from urllib.parse import urlencode

from django.conf import settings
from django.utils import timezone

from .models import ConsentRequest, TenantConsent

logger = logging.getLogger(__name__)

ADMIN_CONSENT_URL = "https://login.microsoftonline.com/organizations/v2.0/adminconsent"

#: Read-only scopes only. BUILD_PLAN §13.7: "A Global Admin who encounters an
#: unexpected write permission will stop and escalate, and that costs a week."
REQUESTED_SCOPES = [
    "Organization.Read.All",
    "Directory.Read.All",
    "Domain.Read.All",
    "Policy.Read.All",
    "RoleManagement.Read.Directory",
    "AuditLog.Read.All",
    "UserAuthenticationMethod.Read.All",
    "Reports.Read.All",
    "SecurityEvents.Read.All",
    "ThreatIndicators.Read.All",
    "Application.Read.All",
    "InformationProtectionPolicy.Read.All",
    "IdentityRiskyUser.Read.All",  # Entra ID P2: Identity Protection risk
    "AccessReview.Read.All",  # Entra ID P2: access reviews
    "ReportSettings.Read.All",  # usage report pseudonymisation setting
    "DeviceManagementConfiguration.Read.All",  # Intune: compliance, configuration, endpoint security
    "DeviceManagementManagedDevices.Read.All",  # Intune: managed device state
    "DeviceManagementApps.Read.All",  # Intune: app protection policies
    "DeviceManagementServiceConfig.Read.All",  # Intune: enrolment and Defender connector
    "SecurityIncident.Read.All",  # Defender XDR incidents
    "SecurityIdentitiesHealth.Read.All",  # Defender for Identity sensor health
    "SharePointTenantSettings.Read.All",  # SharePoint and OneDrive sharing settings
]


class ConsentError(Exception):
    """The callback could not be trusted and no consent was recorded."""


def build_consent_url(engagement, tenant, user) -> tuple[str, ConsentRequest]:
    """Create a single-use state token and the link to send the customer."""
    request = ConsentRequest.objects.create(engagement=engagement, tenant=tenant, created_by=user)
    query = urlencode(
        {
            "client_id": settings.CPS_APP_ID,
            "scope": "https://graph.microsoft.com/.default",
            "redirect_uri": settings.CONSENT_REDIRECT_URI,
            "state": request.state_token,
        }
    )
    return f"{ADMIN_CONSENT_URL}?{query}", request


def handle_callback(
    *,
    state: str,
    tenant_guid: str,
    admin_consent: str | None,
    error: str | None = None,
    error_description: str | None = None,
):
    """Validate a consent callback and record the grant.

    BUILD_PLAN §13.4 requires TWO checks, and the second is the one that is easy
    to omit:

    1. the state token is valid and unused; and
    2. the ``tenant`` parameter returned matches the tenant GUID on the
       engagement record.

    Omitting the second allows consent from an unexpected tenant to be recorded
    against the wrong customer — listed in §16 as a serious confidentiality
    breach, and the exact failure the runbook's one-folder-per-engagement rule
    exists to prevent in the manual process.
    """
    if not state:
        raise ConsentError("The consent callback carried no state token.")

    request = (
        ConsentRequest.objects.select_related("tenant", "engagement")
        .filter(state_token=state)
        .first()
    )
    if request is None:
        raise ConsentError("Unrecognised consent state token.")
    if not request.is_usable:
        raise ConsentError(
            "This consent link has already been used or has expired. Generate a new one."
        )

    if error:
        request.mark_used()
        raise ConsentError(f"The administrator did not grant consent: {error_description or error}")

    if admin_consent not in ("True", "true", True):
        request.mark_used()
        raise ConsentError("The consent callback did not confirm an admin grant.")

    expected = (request.tenant.tenant_id or "").lower()
    returned = (tenant_guid or "").lower()
    if not returned:
        raise ConsentError("The consent callback did not return a tenant identifier.")
    if returned != expected:
        # Refuse rather than record. A mismatch means someone consented from a
        # tenant other than the one on the engagement.
        logger.error(
            "Consent tenant mismatch: expected %s, callback returned %s (request %s).",
            expected,
            returned,
            request.pk,
        )
        raise ConsentError(
            f"The consenting tenant ({returned}) does not match the tenant on this "
            f"engagement ({expected}). No consent has been recorded. Confirm the tenant "
            f"ID with the customer before reissuing the link."
        )

    request.mark_used()

    # Supersede any earlier grant rather than accumulating active consents.
    TenantConsent.objects.filter(tenant=request.tenant, is_active=True).update(
        is_active=False, revoked_at=timezone.now()
    )
    consent = TenantConsent.objects.create(
        tenant=request.tenant,
        tenant_guid=returned,
        consented_at=timezone.now(),
        granted_scopes=REQUESTED_SCOPES,
        requested_by=request.created_by,
        is_active=True,
    )
    return consent, request
