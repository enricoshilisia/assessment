"""An Azure collector with no visible subscription must not report zeros.

Found against a real run: every azure.* collector returned OK with 0 storage
accounts, 0 key vaults and 0 policy assignments, because the application could
not see a single subscription. In a report that is indistinguishable from a
clean estate — the silent gap BUILD_PLAN §13.6 forbids.
"""

import pytest

from apps.collectors.azure.base import AzureCollector
from apps.collectors.base import UnauthorisedError


@pytest.mark.django_db
def test_no_visible_subscription_raises_rather_than_returning_empty(tenant):
    assert tenant.subscriptions.count() == 0

    with pytest.raises(UnauthorisedError) as exc:
        AzureCollector.subscriptions_in_scope(tenant)

    message = str(exc.value)
    assert "access gap" in message
    assert "Reader @ Tenant Root Group" in exc.value.missing_roles
    assert "grant-customer-roles" in exc.value.remediation


@pytest.mark.django_db
def test_subscriptions_are_returned_when_visible(tenant):
    from apps.customers.models import AzureSubscription

    AzureSubscription.objects.create(
        tenant=tenant,
        subscription_id="11111111-1111-1111-1111-111111111111",
        display_name="Production",
        is_in_scope=True,
    )
    assert len(AzureCollector.subscriptions_in_scope(tenant)) == 1


@pytest.mark.django_db
def test_out_of_scope_subscriptions_are_excluded(tenant):
    from apps.customers.models import AzureSubscription

    AzureSubscription.objects.create(
        tenant=tenant,
        subscription_id="22222222-2222-2222-2222-222222222222",
        display_name="Sandbox",
        is_in_scope=False,
    )
    # Scoping every subscription out is still an access gap for this run: the
    # collectors would otherwise report zeros for a deliberately narrowed estate.
    with pytest.raises(UnauthorisedError):
        AzureCollector.subscriptions_in_scope(tenant)


@pytest.mark.django_db
def test_a_collector_reports_unauthorised_rather_than_ok(tenant, admin_user):
    """End to end: the runner must record this as unauthorised, not OK."""
    from apps.collectors.models import ResultStatus
    from apps.collectors.registry import get_collector
    from apps.connections.models import TenantConsent

    consent = TenantConsent.objects.create(
        tenant=tenant, tenant_guid=tenant.tenant_id, requested_by=admin_user
    )
    collector = get_collector("azure.storage_replication")
    collector.authenticate = lambda _consent: object()  # never reached

    result = collector.run(consent, tenant)
    assert result["status"] == ResultStatus.UNAUTHORISED
    assert result["payload"] is None
    assert "access gap" in result["error_detail"]
