"""Creating an engagement from a customer's page must not ask for the customer."""

import pytest

from apps.engagements.models import Engagement


@pytest.mark.django_db
def test_customer_field_is_shown_when_there_is_no_context(client, admin_user):
    client.force_login(admin_user)
    html = client.get("/engagements/new/").content.decode()
    assert 'name="customer"' in html


@pytest.mark.django_db
def test_customer_field_is_removed_when_arriving_from_a_customer(client, admin_user, customer):
    client.force_login(admin_user)
    html = client.get(f"/engagements/new/?customer={customer.slug}").content.decode()

    assert 'name="customer"' not in html
    # Shown as context instead, and carried through the POST so a validation
    # error does not silently drop back to "pick a customer".
    assert customer.name in html
    assert 'name="customer_slug"' in html


@pytest.mark.django_db
def test_country_defaults_to_the_customers_country(client, admin_user, customer):
    client.force_login(admin_user)
    html = client.get(f"/engagements/new/?customer={customer.slug}").content.decode()
    assert f'value="{customer.country_id}" selected' in html


@pytest.mark.django_db
def test_engagement_is_bound_to_the_context_customer(client, admin_user, customer):
    client.force_login(admin_user)
    response = client.post(
        f"/engagements/new/?customer={customer.slug}",
        {
            "title": "Copilot readiness",
            "country": customer.country_id,
            "customer_slug": customer.slug,
        },
        follow=True,
    )
    assert response.status_code == 200
    engagement = Engagement.objects.get(title="Copilot readiness")
    assert engagement.customer == customer


@pytest.mark.django_db
def test_lead_defaults_to_the_creator(client, admin_user, customer):
    """An unset forward FK raises rather than returning None; regression test."""
    client.force_login(admin_user)
    client.post(
        f"/engagements/new/?customer={customer.slug}",
        {
            "title": "No lead chosen",
            "country": customer.country_id,
            "customer_slug": customer.slug,
        },
        follow=True,
    )
    engagement = Engagement.objects.get(title="No lead chosen")
    assert engagement.lead == admin_user
    assert admin_user in engagement.team.all()


@pytest.mark.django_db
def test_unknown_customer_slug_is_a_404(client, admin_user):
    client.force_login(admin_user)
    assert client.get("/engagements/new/?customer=does-not-exist").status_code == 404
