"""One-step assessment creation.

The granular flow needs five pages and four navigations before anything can be
collected, and each step dead-ends with an error naming the next one. This
collapses the common case into a single submit without bypassing any rule.
"""

from unittest.mock import patch

import pytest

from apps.catalog.models import Framework, FrameworkStatus
from apps.customers.models import Customer, CustomerTenant
from apps.engagements.models import Assessment, Engagement

TENANT_GUID = "59ad7313-29ed-4425-bd52-4babdcc2208a"


class _Response:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


def _discovery_ok(tenant=TENANT_GUID):
    return _Response(200, {"issuer": f"https://login.microsoftonline.com/{tenant}/v2.0"})


@pytest.fixture
def published_framework(db):
    framework = Framework.objects.create(
        slug="test-framework",
        name="Test Framework",
        version="1.0",
        status=FrameworkStatus.PUBLISHED,
    )
    return framework


@pytest.mark.django_db
def test_creates_customer_tenant_engagement_and_assessment_in_one_submit(
    client, admin_user, published_framework, kenya
):
    client.force_login(admin_user)
    with patch("apps.connections.discovery.requests.get", return_value=_discovery_ok()):
        response = client.post(
            "/engagements/start/",
            {
                "customer_name": "Brand New Bank",
                "country": kenya.pk,
                "tenant_domain": "brandnew.co.ke",
                "framework": published_framework.pk,
            },
            follow=True,
        )
    assert response.status_code == 200

    customer = Customer.objects.get(name="Brand New Bank")
    tenant = CustomerTenant.objects.get(customer=customer)
    engagement = Engagement.objects.get(customer=customer)
    assessment = Assessment.objects.get(engagement=engagement)

    # The tenant ID was resolved from the domain, not typed.
    assert tenant.tenant_id == TENANT_GUID
    assert tenant.primary_domain == "brandnew.co.ke"
    assert tenant.is_default is True
    # Title defaults to the framework so the field can be left empty.
    assert engagement.title == published_framework.name
    assert engagement.lead == admin_user
    assert assessment.tenant == tenant
    assert assessment.framework == published_framework


@pytest.mark.django_db
def test_reuses_an_existing_customer_and_tenant(
    client, admin_user, published_framework, customer, tenant
):
    client.force_login(admin_user)
    client.post(
        "/engagements/start/",
        {
            "existing_customer": customer.pk,
            "framework": published_framework.pk,
            "title": "Second engagement",
        },
        follow=True,
    )
    engagement = Engagement.objects.get(title="Second engagement")
    assert engagement.customer == customer
    # No duplicate tenant created for a customer that already has one.
    assert CustomerTenant.objects.filter(customer=customer).count() == 1
    assert Assessment.objects.get(engagement=engagement).tenant == tenant


@pytest.mark.django_db
def test_requires_a_tenant_for_a_brand_new_customer(client, admin_user, published_framework, kenya):
    """Without a tenant there is nothing to collect from, so refuse early."""
    client.force_login(admin_user)
    response = client.post(
        "/engagements/start/",
        {
            "customer_name": "No Tenant Ltd",
            "country": kenya.pk,
            "framework": published_framework.pk,
        },
    )
    assert response.status_code == 200
    assert not Customer.objects.filter(name="No Tenant Ltd").exists()
    assert b"domain or its directory ID" in response.content


@pytest.mark.django_db
def test_requires_a_customer(client, admin_user, published_framework):
    client.force_login(admin_user)
    response = client.post(
        "/engagements/start/",
        {"framework": published_framework.pk, "tenant_id": TENANT_GUID},
    )
    assert response.status_code == 200
    assert b"existing customer or give a name" in response.content


@pytest.mark.django_db
def test_nothing_is_created_when_validation_fails(client, admin_user, published_framework, kenya):
    """The whole thing is atomic: a partial customer with no engagement is worse
    than nothing, because it looks like real data on the portfolio."""
    client.force_login(admin_user)
    before = Customer.objects.count()
    client.post(
        "/engagements/start/",
        {"customer_name": "Half Created", "country": kenya.pk},  # no framework
    )
    assert Customer.objects.count() == before


@pytest.mark.django_db
def test_page_warns_when_no_framework_is_published(client, admin_user):
    Framework.objects.all().delete()
    client.force_login(admin_user)
    response = client.get("/engagements/start/")
    assert b"No published framework" in response.content


@pytest.mark.django_db
def test_role_without_permission_is_refused(client, viewer):
    client.force_login(viewer)
    response = client.post("/engagements/start/", {}, follow=True)
    assert Engagement.objects.count() == 0
    assert b"cannot create engagements" in response.content
