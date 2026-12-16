"""Tenant discovery from a domain name.

Network calls are mocked: these must pass on a laptop with no connectivity, and
must not depend on Microsoft's uptime.
"""

from unittest.mock import patch

import pytest
import requests

from apps.connections.discovery import (
    DiscoveryUnavailable,
    TenantNotFound,
    discover_tenant_id,
    verify_domain_matches_tenant,
)

TENANT = "59ad7313-29ed-4425-bd52-4babdcc2208a"


class _Response:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


def _ok(tenant=TENANT):
    return _Response(200, {"issuer": f"https://login.microsoftonline.com/{tenant}/v2.0"})


def test_discovers_tenant_id_from_domain():
    with patch("apps.connections.discovery.requests.get", return_value=_ok()):
        assert discover_tenant_id("contoso.onmicrosoft.com") == TENANT


def test_domain_is_normalised():
    with patch("apps.connections.discovery.requests.get", return_value=_ok()) as get:
        discover_tenant_id("  @CONTOSO.co.ke ")
    assert "contoso.co.ke" in get.call_args[0][0]


def test_non_tenant_domain_raises_not_found():
    with (
        patch("apps.connections.discovery.requests.get", return_value=_Response(400)),
        pytest.raises(TenantNotFound),
    ):
        discover_tenant_id("example.com")


def test_network_failure_is_distinct_from_not_found():
    """A blip must not be read as 'this customer has no tenant'."""
    with (
        patch(
            "apps.connections.discovery.requests.get",
            side_effect=requests.ConnectionError("no route to host"),
        ),
        pytest.raises(DiscoveryUnavailable),
    ):
        discover_tenant_id("contoso.co.ke")


def test_empty_domain_raises_not_found():
    with pytest.raises(TenantNotFound):
        discover_tenant_id("")


def test_verify_accepts_a_matching_guid():
    with patch("apps.connections.discovery.requests.get", return_value=_ok()):
        consistent, message = verify_domain_matches_tenant("contoso.co.ke", TENANT)
    assert consistent is True
    assert "Verified" in message


def test_verify_rejects_a_mismatched_guid():
    """The check that stops one customer's consent landing on another's record."""
    with patch("apps.connections.discovery.requests.get", return_value=_ok()):
        consistent, message = verify_domain_matches_tenant(
            "contoso.co.ke", "99999999-9999-9999-9999-999999999999"
        )
    assert consistent is False
    assert TENANT in message


def test_verify_does_not_block_when_discovery_is_unavailable():
    with patch(
        "apps.connections.discovery.requests.get",
        side_effect=requests.Timeout("timed out"),
    ):
        consistent, _ = verify_domain_matches_tenant("contoso.co.ke", TENANT)
    assert consistent is True


# --------------------------------------------------------------------------
# Form integration
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_form_fills_tenant_id_from_domain():
    from apps.customers.forms import CustomerTenantForm

    with patch("apps.connections.discovery.requests.get", return_value=_ok()):
        form = CustomerTenantForm({"label": "Head office", "primary_domain": "contoso.co.ke"})
        assert form.is_valid(), form.errors
    assert form.cleaned_data["tenant_id"] == TENANT


@pytest.mark.django_db
def test_form_refuses_a_guid_that_contradicts_the_domain():
    from apps.customers.forms import CustomerTenantForm

    with patch("apps.connections.discovery.requests.get", return_value=_ok()):
        form = CustomerTenantForm(
            {
                "label": "Head office",
                "primary_domain": "contoso.co.ke",
                "tenant_id": "99999999-9999-9999-9999-999999999999",
            }
        )
        assert form.is_valid() is False
    assert "tenant_id" in form.errors


@pytest.mark.django_db
def test_form_reports_a_domain_that_is_not_a_tenant():
    from apps.customers.forms import CustomerTenantForm

    with patch("apps.connections.discovery.requests.get", return_value=_Response(400)):
        form = CustomerTenantForm(
            {"label": "Head office", "primary_domain": "not-a-tenant.example"}
        )
        assert form.is_valid() is False
    assert "primary_domain" in form.errors


@pytest.mark.django_db
def test_form_accepts_a_directory_id_with_no_domain():
    """The common case where the customer has no custom domain."""
    from apps.customers.forms import CustomerTenantForm

    with patch("apps.connections.discovery.requests.get", return_value=_ok()):
        form = CustomerTenantForm({"label": "Head office", "tenant_id": TENANT})
        assert form.is_valid(), form.errors
    assert form.cleaned_data["tenant_id"] == TENANT
    assert form.cleaned_data["primary_domain"] == ""


@pytest.mark.django_db
def test_form_rejects_a_directory_id_that_is_not_a_real_tenant():
    from apps.customers.forms import CustomerTenantForm

    with patch("apps.connections.discovery.requests.get", return_value=_Response(400)):
        form = CustomerTenantForm(
            {"label": "Head office", "tenant_id": "00000000-0000-0000-0000-000000000000"}
        )
        assert form.is_valid() is False
    assert "tenant_id" in form.errors


@pytest.mark.django_db
def test_form_requires_at_least_one_identifier():
    from apps.customers.forms import CustomerTenantForm

    form = CustomerTenantForm({"label": "Head office"})
    assert form.is_valid() is False
    # Read the raw messages, not the rendered HTML — form.errors escapes the
    # apostrophe to &#x27; and a substring match on that is a trap.
    assert any("domain or its directory" in message for message in form.non_field_errors()), (
        form.non_field_errors()
    )


@pytest.mark.django_db
def test_form_keeps_a_directory_id_when_discovery_is_unavailable():
    """A network blip must not block recording a tenant."""
    from apps.customers.forms import CustomerTenantForm

    with patch(
        "apps.connections.discovery.requests.get",
        side_effect=requests.Timeout("timed out"),
    ):
        form = CustomerTenantForm({"label": "Head office", "tenant_id": TENANT})
        assert form.is_valid(), form.errors
    assert form.cleaned_data["tenant_id"] == TENANT


@pytest.mark.django_db
def test_domains_collector_backfills_a_missing_primary_domain(tenant):
    """A tenant added by GUID alone gets its domain from the first collection."""
    from apps.collectors.microsoft.graph_org import DomainsCollector

    tenant.primary_domain = ""
    tenant.save(update_fields=["primary_domain"])

    DomainsCollector._backfill_primary_domain(
        tenant,
        [
            {"name": "other.example", "is_default": False, "is_verified": True},
            {"name": "contoso.onmicrosoft.com", "is_default": True, "is_verified": True},
        ],
    )
    tenant.refresh_from_db()
    assert tenant.primary_domain == "contoso.onmicrosoft.com"


@pytest.mark.django_db
def test_backfill_does_not_overwrite_a_recorded_domain(tenant):
    from apps.collectors.microsoft.graph_org import DomainsCollector

    original = tenant.primary_domain
    DomainsCollector._backfill_primary_domain(
        tenant, [{"name": "something.else", "is_default": True, "is_verified": True}]
    )
    tenant.refresh_from_db()
    assert tenant.primary_domain == original


@pytest.mark.django_db
def test_lookup_endpoint_returns_the_fragment(client, admin_user):
    client.force_login(admin_user)
    with patch("apps.connections.discovery.requests.get", return_value=_ok()):
        response = client.get("/connections/lookup-tenant/", {"primary_domain": "contoso.co.ke"})
    assert response.status_code == 200
    assert TENANT.encode() in response.content
