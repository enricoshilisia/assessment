"""Deleting a customer destroys the evidence behind their findings."""

import pytest

from apps.audit.models import AuditEvent
from apps.customers.models import Customer


@pytest.mark.django_db
def test_confirmation_page_lists_what_would_be_destroyed(client, admin_user, customer, tenant):
    client.force_login(admin_user)
    response = client.get(f"/customers/{customer.slug}/delete/")
    assert response.status_code == 200
    assert b"cannot be undone" in response.content
    assert b"Tenants" in response.content


@pytest.mark.django_db
def test_wrong_name_deletes_nothing(client, admin_user, customer):
    client.force_login(admin_user)
    client.post(f"/customers/{customer.slug}/delete/", {"confirm_name": "not the name"})
    assert Customer.objects.filter(pk=customer.pk).exists()


@pytest.mark.django_db
def test_matching_name_deletes_the_customer(client, admin_user, customer):
    client.force_login(admin_user)
    slug, name = customer.slug, customer.name
    client.post(f"/customers/{slug}/delete/", {"confirm_name": name}, follow=True)
    assert not Customer.objects.filter(pk=customer.pk).exists()

    # The audit row is written before deletion and outlives the object, since
    # the log is append-only and is the only remaining trace.
    event = AuditEvent.objects.filter(action="customer.deleted").latest("at")
    assert event.metadata["customer"] == name
    assert "destroyed" in event.metadata


@pytest.mark.django_db
def test_a_customer_with_reports_cannot_be_deleted(client, admin_user, customer, engagement):
    """A report is a deliverable; its findings must stay traceable to evidence."""
    from apps.reporting.models import Report, ReportTemplate

    template = ReportTemplate.objects.create(name="Standard", uploaded_by=admin_user)
    Report.objects.create(
        engagement=engagement,
        template=template,
        reference=f"{engagement.reference}-R1",
        generated_by=admin_user,
    )
    client.force_login(admin_user)
    response = client.post(
        f"/customers/{customer.slug}/delete/",
        {"confirm_name": customer.name},
        follow=True,
    )
    assert Customer.objects.filter(pk=customer.pk).exists()
    assert b"cannot be deleted" in response.content


@pytest.mark.django_db
def test_consultant_cannot_delete(client, consultant, customer):
    """Narrower than create: consultants make customers, they do not destroy them."""
    client.force_login(consultant)
    response = client.post(
        f"/customers/{customer.slug}/delete/",
        {"confirm_name": customer.name},
        follow=True,
    )
    assert Customer.objects.filter(pk=customer.pk).exists()
    assert b"Platform Administrator or Practice Lead" in response.content


@pytest.mark.django_db
def test_deactivate_preserves_everything(client, admin_user, customer, tenant):
    client.force_login(admin_user)
    client.post(f"/customers/{customer.slug}/deactivate/", follow=True)

    customer.refresh_from_db()
    assert customer.is_active is False
    assert customer.tenants.count() == 1
    assert AuditEvent.objects.filter(action="customer.deactivated").exists()


@pytest.mark.django_db
def test_deactivate_toggles_back(client, admin_user, customer):
    client.force_login(admin_user)
    client.post(f"/customers/{customer.slug}/deactivate/")
    client.post(f"/customers/{customer.slug}/deactivate/")
    customer.refresh_from_db()
    assert customer.is_active is True
