"""Every view renders. Catches template errors that unit tests never reach."""

import pytest
from django.urls import reverse

from apps.collectors.models import CollectionRun
from apps.reporting.models import Report, ReportTemplate


@pytest.fixture
def signed_in(client, admin_user):
    client.force_login(admin_user)
    return client


LIST_VIEWS = [
    "analytics:dashboard",
    "analytics:connection_health",
    "customers:list",
    "customers:create",
    "engagements:list",
    "engagements:create",
    "catalog:list",
    "catalog:import_yaml",
    "taxonomy:list",
    "taxonomy:coverage",
    "jurisdictions:list",
    "collectors:run_list",
    "collectors:catalogue",
    "usage:run_list",
    "findings:list",
    "findings:latent_list",
    "reporting:list",
    "audit:log",
    "accounts:user_list",
    "accounts:profile",
]


@pytest.mark.parametrize("route", LIST_VIEWS)
def test_view_renders(signed_in, route):
    response = signed_in.get(reverse(route))
    assert response.status_code == 200, f"{route} returned {response.status_code}"


def test_login_page_renders_without_authentication(db, client):
    response = client.get(reverse("accounts:login"))
    assert response.status_code == 200
    assert b"Sign in with Microsoft" in response.content or b"not configured" in response.content


def test_health_endpoint(db, client):
    response = client.get(reverse("core:health"))
    assert response.status_code == 200
    assert response.json()["checks"]["database"] == "ok"


def test_dashboard_requires_authentication(db, client):
    response = client.get(reverse("analytics:dashboard"))
    assert response.status_code == 302
    assert "/accounts/login/" in response["Location"]


def test_customer_detail_renders(signed_in, customer):
    response = signed_in.get(reverse("customers:detail", args=[customer.slug]))
    assert response.status_code == 200
    assert customer.name.encode() in response.content


def test_old_engagement_url_redirects_to_the_project_workspace(signed_in, engagement):
    """Bookmarks and links pasted into Teams outlive a restructure."""
    response = signed_in.get(reverse("engagements:detail", args=[engagement.pk]))
    assert response.status_code == 302
    assert response["Location"] == reverse("projects:scope", args=[engagement.reference])


def test_project_workspace_renders(signed_in, engagement):
    response = signed_in.get(reverse("projects:scope", args=[engagement.reference]))
    assert response.status_code == 200
    assert engagement.reference.encode() in response.content


def test_framework_detail_renders(signed_in, framework):
    response = signed_in.get(reverse("catalog:detail", args=[framework.pk]))
    assert response.status_code == 200


def test_framework_yaml_export_downloads(signed_in, framework):
    response = signed_in.get(reverse("catalog:export_yaml", args=[framework.pk]))
    assert response.status_code == 200
    assert response["Content-Type"] == "application/x-yaml"
    assert b"framework:" in response.content


def test_tenant_connection_page_renders(signed_in, tenant):
    response = signed_in.get(reverse("connections:tenant_detail", args=[tenant.pk]))
    assert response.status_code == 200
    # The two manual customer steps must be visible and pre-filled.
    assert b"az role assignment create" in response.content
    assert b"Global Reader" in response.content


def test_collection_run_detail_and_progress_render(signed_in, tenant, admin_user):
    run = CollectionRun.objects.create(tenant=tenant, triggered_by=admin_user)

    assert signed_in.get(reverse("collectors:run_detail", args=[run.pk])).status_code == 200
    assert signed_in.get(reverse("collectors:run_progress", args=[run.pk])).status_code == 200


def test_consent_callback_with_a_bad_state_renders_the_failure_page(db, client):
    response = client.get(
        reverse("connections:consent_callback"),
        {"state": "bogus", "tenant": "x", "admin_consent": "True"},
    )
    assert response.status_code == 400
    assert b"not recorded" in response.content.lower()


def test_report_detail_renders(signed_in, engagement, admin_user, tmp_path):
    template = ReportTemplate.objects.create(
        name="CPS standard", uploaded_by=admin_user, docx_file="report_templates/t.docx"
    )
    report = Report.objects.create(
        engagement=engagement, template=template, generated_by=admin_user
    )
    response = signed_in.get(reverse("reporting:detail", args=[report.pk]))
    assert response.status_code == 200


def test_viewer_cannot_reach_the_audit_log(client, viewer):
    client.force_login(viewer)
    assert client.get(reverse("audit:log")).status_code == 403


def test_viewer_cannot_create_a_customer(client, viewer):
    client.force_login(viewer)
    assert client.get(reverse("customers:create")).status_code == 403
