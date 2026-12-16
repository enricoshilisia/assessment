"""An empty subscription list is ambiguous and must not read as success.

ARM lists only the subscriptions the caller holds a role on, and returns HTTP
200 with an empty collection when it holds none. Confirmed against a live
tenant: GET /subscriptions returned 200 with zero results while the tenant root
management group returned 403 — the application had no Azure role at all, yet
azure.subscriptions reported OK.
"""

from unittest.mock import MagicMock, patch

import pytest

from apps.collectors.base import UnauthorisedError
from apps.collectors.registry import get_collector


def _subscription_client(subscriptions):
    client = MagicMock()
    client.subscriptions.list.return_value = subscriptions
    return client


def _subscription(sub_id="s-1", name="Production", state="Enabled"):
    subscription = MagicMock()
    subscription.subscription_id = sub_id
    subscription.display_name = name
    subscription.state = state
    return subscription


@pytest.mark.django_db
def test_no_subscriptions_and_no_root_group_is_an_access_gap(tenant):
    collector = get_collector("azure.subscriptions")

    with (
        patch("azure.mgmt.resource.SubscriptionClient", return_value=_subscription_client([])),
        patch(
            "azure.mgmt.managementgroups.ManagementGroupsAPI",
            side_effect=Exception("AuthorizationFailed"),
        ),
        pytest.raises(UnauthorisedError) as exc,
    ):
        collector.collect(object(), tenant)

    message = str(exc.value)
    assert "no Azure role assignment" in message
    assert "not an empty Azure estate" in message
    assert "Reader @ Tenant Root Group" in exc.value.missing_roles
    assert "az role assignment create" in exc.value.remediation


@pytest.mark.django_db
def test_no_subscriptions_but_readable_root_group_is_a_genuine_empty_estate(tenant):
    """A tenant that really has no Azure estate must still report OK."""
    collector = get_collector("azure.subscriptions")

    with (
        patch("azure.mgmt.resource.SubscriptionClient", return_value=_subscription_client([])),
        patch("azure.mgmt.managementgroups.ManagementGroupsAPI") as mg,
    ):
        mg.return_value.management_groups.get.return_value = MagicMock()
        payload = collector.collect(object(), tenant)

    assert payload["subscription_count"] == 0


@pytest.mark.django_db
def test_subscriptions_are_recorded_against_the_tenant(tenant):
    from apps.customers.models import AzureSubscription

    collector = get_collector("azure.subscriptions")
    with patch(
        "azure.mgmt.resource.SubscriptionClient",
        return_value=_subscription_client([_subscription()]),
    ):
        payload = collector.collect(object(), tenant)

    assert payload["subscription_count"] == 1
    assert payload["enabled_count"] == 1
    # Synced so the next run's scoping sees the real estate, not a stale list.
    assert AzureSubscription.objects.filter(tenant=tenant, subscription_id="s-1").exists()


@pytest.mark.django_db
def test_the_run_records_this_as_unauthorised_not_ok(tenant, admin_user):
    """End to end through the runner: status must not be OK."""
    from apps.collectors.models import ResultStatus
    from apps.connections.models import TenantConsent

    consent = TenantConsent.objects.create(
        tenant=tenant, tenant_guid=tenant.tenant_id, requested_by=admin_user
    )
    collector = get_collector("azure.subscriptions")
    collector.authenticate = lambda _consent: object()

    with (
        patch("azure.mgmt.resource.SubscriptionClient", return_value=_subscription_client([])),
        patch(
            "azure.mgmt.managementgroups.ManagementGroupsAPI",
            side_effect=Exception("AuthorizationFailed"),
        ),
    ):
        result = collector.run(consent, tenant)

    assert result["status"] == ResultStatus.UNAUTHORISED
    assert result["payload"] is None
