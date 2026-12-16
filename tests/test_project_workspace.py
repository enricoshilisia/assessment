"""The project workspace — six phase tabs, one place per project.

The behaviour worth protecting here is navigational rather than numerical: that
every tab stays reachable, that phase state reflects what actually exists rather
than a status field someone forgot to update, and that a gap reads as a gap.
"""

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.collectors.models import CollectionRun, CollectorResult, ResultStatus
from apps.engagements.phases import PHASE_ORDER, PhaseState, build_progress


@pytest.fixture
def signed_in(client, admin_user):
    client.force_login(admin_user)
    return client


@pytest.fixture
def assessment(db, engagement, framework, tenant):
    from apps.engagements.models import Assessment

    return Assessment.objects.create(engagement=engagement, framework=framework, tenant=tenant)


# --------------------------------------------------------------------------
# Tabs render and stay reachable
# --------------------------------------------------------------------------


@pytest.mark.parametrize("tab", PHASE_ORDER)
@pytest.mark.django_db
def test_every_tab_renders(signed_in, engagement, tab):
    response = signed_in.get(reverse(f"projects:{tab}", args=[engagement.reference]))
    assert response.status_code == 200, f"{tab} returned {response.status_code}"


@pytest.mark.parametrize("tab", PHASE_ORDER)
@pytest.mark.django_db
def test_every_tab_is_reachable_on_an_empty_project(signed_in, engagement, tab):
    """State is information, never permission.

    Consultants legitimately work out of order. A tab that 404s or redirects
    because an earlier phase is incomplete would be wrong about the job.
    """
    response = signed_in.get(reverse(f"projects:{tab}", args=[engagement.reference]))
    assert response.status_code == 200
    # Every other tab is still linked from this one.
    for other in PHASE_ORDER:
        assert reverse(f"projects:{other}", args=[engagement.reference]).encode() in (
            response.content
        )


@pytest.mark.django_db
def test_workspace_requires_authentication(client, engagement):
    response = client.get(reverse("projects:scope", args=[engagement.reference]))
    assert response.status_code in (302, 403)


@pytest.mark.django_db
def test_unknown_reference_is_not_found(signed_in):
    assert signed_in.get(reverse("projects:scope", args=["CPS-1999-9999"])).status_code == 404


# --------------------------------------------------------------------------
# Phase state
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_empty_project_needs_scoping(engagement):
    progress = build_progress(engagement)
    assert progress.get("scope").state == PhaseState.ACTIVE
    assert progress.next_step.key == "scope"
    assert progress.completed_count == 0


@pytest.mark.django_db
def test_scope_completes_once_a_framework_and_tenant_exist(engagement, assessment):
    progress = build_progress(engagement)
    assert progress.get("scope").state == PhaseState.DONE


@pytest.mark.django_db
def test_tenant_without_consent_blocks_connect(engagement, assessment):
    """A consent gap is blocking, and outranks later unstarted work."""
    progress = build_progress(engagement)
    connect = progress.get("connect")

    assert connect.state == PhaseState.BLOCKED
    assert progress.next_step.key == "connect"
    assert "consent" in connect.next_action.lower()


@pytest.mark.django_db
def test_unauthorised_collectors_flag_attention_not_success(engagement, assessment, admin_user):
    """Never a silent gap: a partial collection must not read as complete."""
    run = CollectionRun.objects.create(
        tenant=assessment.tenant,
        status="partial",
        started_at=timezone.now(),
        finished_at=timezone.now(),
        triggered_by=admin_user,
    )
    CollectorResult.objects.create(
        run=run,
        collector_key="graph.organization",
        service="graph",
        auth_tier="a",
        status=ResultStatus.OK,
        payload={},
    )
    CollectorResult.objects.create(
        run=run,
        collector_key="purview.dlp_policies",
        service="exchange_compliance",
        auth_tier="b",
        status=ResultStatus.UNAUTHORISED,
        payload=None,
    )
    assessment.collection_run = run
    assessment.save(update_fields=["collection_run"])

    phase = build_progress(engagement).get("collect")
    assert phase.state == PhaseState.ATTENTION
    assert phase.detail == "1 not collected"


@pytest.mark.django_db
def test_clean_collection_completes_the_phase(engagement, assessment, admin_user):
    run = CollectionRun.objects.create(
        tenant=assessment.tenant,
        status="complete",
        started_at=timezone.now(),
        finished_at=timezone.now(),
        triggered_by=admin_user,
    )
    CollectorResult.objects.create(
        run=run,
        collector_key="graph.organization",
        service="graph",
        auth_tier="a",
        status=ResultStatus.OK,
        payload={},
    )
    assessment.collection_run = run
    assessment.save(update_fields=["collection_run"])

    assert build_progress(engagement).get("collect").state == PhaseState.DONE


@pytest.mark.django_db
def test_usage_absent_is_pending_not_blocked(engagement, assessment):
    """Usage is optional. An unstarted optional step must not read as broken."""
    phase = build_progress(engagement).get("usage")
    assert phase.state == PhaseState.PENDING


@pytest.mark.django_db
def test_blocked_outranks_attention_and_pending_as_next_step(engagement, assessment):
    progress = build_progress(engagement)
    # Connect is blocked (no consent); collect and report are merely unstarted.
    assert progress.next_step.state == PhaseState.BLOCKED
    assert progress.next_step.key == "connect"


# --------------------------------------------------------------------------
# Redirects
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_old_engagement_url_redirects(signed_in, engagement):
    response = signed_in.get(reverse("engagements:detail", args=[engagement.pk]))
    assert response.status_code == 302
    assert response["Location"] == reverse("projects:scope", args=[engagement.reference])


@pytest.mark.django_db
def test_old_url_can_target_a_specific_tab(signed_in, engagement):
    response = signed_in.get(
        reverse("engagements:detail", args=[engagement.pk]), {"tab": "collect"}
    )
    assert response["Location"] == reverse("projects:collect", args=[engagement.reference])


# --------------------------------------------------------------------------
# Framework switcher
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_switcher_is_hidden_with_one_framework(signed_in, engagement, assessment):
    response = signed_in.get(reverse("projects:assess", args=[engagement.reference]))
    assert response.context["show_framework_switcher"] is False


@pytest.mark.django_db
def test_switcher_appears_with_two_frameworks(signed_in, engagement, assessment, tenant):
    from apps.catalog.models import Framework, FrameworkStatus
    from apps.engagements.models import Assessment

    second = Framework.objects.create(
        slug="second",
        name="Second framework",
        version="1.0",
        status=FrameworkStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    Assessment.objects.create(engagement=engagement, framework=second, tenant=tenant)

    response = signed_in.get(reverse("projects:assess", args=[engagement.reference]))
    assert response.context["show_framework_switcher"] is True


@pytest.mark.django_db
def test_shared_tabs_never_show_the_switcher(signed_in, engagement, assessment, tenant):
    """One collection run serves every framework (§2.4).

    A switcher on Collect would imply a separation that does not exist.
    """
    from apps.catalog.models import Framework, FrameworkStatus
    from apps.engagements.models import Assessment

    second = Framework.objects.create(
        slug="second",
        name="Second framework",
        version="1.0",
        status=FrameworkStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    Assessment.objects.create(engagement=engagement, framework=second, tenant=tenant)

    for tab in ("scope", "connect", "collect"):
        response = signed_in.get(reverse(f"projects:{tab}", args=[engagement.reference]))
        assert response.context["show_framework_switcher"] is False, tab


# --------------------------------------------------------------------------
# HTMX partials
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_assertion_saves_over_htmx_and_returns_the_row(signed_in, engagement, admin_user):
    from apps.evidence.models import ConsultantAssertion

    key = ConsultantAssertion.FIELDS[0][0]
    response = signed_in.post(
        reverse("engagements:save_assertion", args=[engagement.pk]),
        {"field_key": key, "answer": "yes", "detail": "Confirmed with the CISO."},
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    # A fragment, not a full page: HTMX swaps this into the row.
    assert b"<!DOCTYPE html>" not in response.content
    assert b"Confirmed with the CISO." in response.content
    assert ConsultantAssertion.objects.filter(engagement=engagement, field_key=key).exists()


@pytest.mark.django_db
def test_assertion_without_htmx_still_redirects(signed_in, engagement):
    from apps.evidence.models import ConsultantAssertion

    key = ConsultantAssertion.FIELDS[0][0]
    response = signed_in.post(
        reverse("engagements:save_assertion", args=[engagement.pk]),
        {"field_key": key, "answer": "no", "detail": ""},
    )
    assert response.status_code == 302
    assert response["Location"] == reverse("projects:scope", args=[engagement.reference])


@pytest.mark.django_db
def test_findings_table_partial_renders(signed_in, engagement, assessment):
    response = signed_in.get(reverse("projects:findings_table", args=[engagement.reference]))
    assert response.status_code == 200
    assert b"<!DOCTYPE html>" not in response.content


@pytest.mark.django_db
def test_project_list_search_returns_a_fragment(signed_in, engagement):
    response = signed_in.get(
        reverse("engagements:list"),
        {"q": engagement.customer.name},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    assert b"<!DOCTYPE html>" not in response.content
    assert engagement.reference.encode() in response.content


@pytest.mark.django_db
def test_project_list_search_excludes_non_matches(signed_in, engagement):
    response = signed_in.get(
        reverse("engagements:list"),
        {"q": "zzz-no-such-customer"},
        headers={"HX-Request": "true"},
    )
    assert engagement.reference.encode() not in response.content


# --------------------------------------------------------------------------
# Navigation
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_project_pages_highlight_projects_in_the_rail(signed_in, engagement):
    response = signed_in.get(reverse("projects:scope", args=[engagement.reference]))
    assert response.context["nav_item"] == "projects"


@pytest.mark.django_db
def test_rail_says_projects_not_engagements(signed_in, engagement):
    response = signed_in.get(reverse("engagements:list"))
    assert b"All projects" in response.content
    assert b"All engagements" not in response.content
