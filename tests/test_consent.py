"""Consent callback validation. BUILD_PLAN §13.4, §16.

The wrong-tenant case is the one that matters: §16 lists "consent recorded
against the wrong customer" as a serious confidentiality breach, and it is
prevented by exactly one check that is easy to forget.
"""

import pytest
from django.utils import timezone

from apps.connections.models import ConsentRequest, TenantConsent
from apps.connections.services import ConsentError, handle_callback


@pytest.fixture
def consent_request(db, engagement, tenant, consultant):
    return ConsentRequest.objects.create(
        engagement=engagement, tenant=tenant, created_by=consultant
    )


def test_valid_callback_records_consent(consent_request, tenant):
    consent, request = handle_callback(
        state=consent_request.state_token,
        tenant_guid=tenant.tenant_id,
        admin_consent="True",
    )

    assert consent.is_active
    assert consent.tenant_guid == tenant.tenant_id
    assert request.used_at is not None


def test_callback_from_a_different_tenant_is_refused(consent_request):
    """The check that stops one customer's consent landing on another's record."""
    with pytest.raises(ConsentError, match="does not match the tenant"):
        handle_callback(
            state=consent_request.state_token,
            tenant_guid="99999999-9999-9999-9999-999999999999",
            admin_consent="True",
        )

    assert not TenantConsent.objects.exists()
    consent_request.refresh_from_db()
    # The token stays usable: the customer may simply have signed in to the wrong
    # tenant, and burning the link would force an avoidable round trip.
    assert consent_request.used_at is None


def test_state_token_is_single_use(consent_request, tenant):
    handle_callback(
        state=consent_request.state_token, tenant_guid=tenant.tenant_id, admin_consent="True"
    )

    with pytest.raises(ConsentError, match="already been used"):
        handle_callback(
            state=consent_request.state_token, tenant_guid=tenant.tenant_id, admin_consent="True"
        )


def test_expired_token_is_refused(consent_request, tenant):
    consent_request.expires_at = timezone.now() - timezone.timedelta(hours=1)
    consent_request.save(update_fields=["expires_at"])

    with pytest.raises(ConsentError, match="expired"):
        handle_callback(
            state=consent_request.state_token, tenant_guid=tenant.tenant_id, admin_consent="True"
        )


def test_unknown_state_token_is_refused(db, tenant):
    with pytest.raises(ConsentError, match="Unrecognised"):
        handle_callback(
            state="not-a-real-token", tenant_guid=tenant.tenant_id, admin_consent="True"
        )


def test_declined_consent_is_not_recorded(consent_request, tenant):
    with pytest.raises(ConsentError, match="did not grant consent"):
        handle_callback(
            state=consent_request.state_token,
            tenant_guid=tenant.tenant_id,
            admin_consent=None,
            error="access_denied",
            error_description="The admin declined.",
        )
    assert not TenantConsent.objects.exists()


def test_new_consent_supersedes_the_previous_one(consent_request, tenant, engagement, consultant):
    handle_callback(
        state=consent_request.state_token, tenant_guid=tenant.tenant_id, admin_consent="True"
    )

    second = ConsentRequest.objects.create(
        engagement=engagement, tenant=tenant, created_by=consultant
    )
    handle_callback(state=second.state_token, tenant_guid=tenant.tenant_id, admin_consent="True")

    assert TenantConsent.objects.filter(tenant=tenant, is_active=True).count() == 1
    assert TenantConsent.objects.filter(tenant=tenant).count() == 2
