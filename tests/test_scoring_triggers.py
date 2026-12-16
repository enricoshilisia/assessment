"""Scoring happens: after collection, on demand, and without losing overrides.

An assessment used to stay "Pending" after a successful collection because
nothing ever called the scoring engine, so no report could be generated.
"""

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.collectors.models import CollectionRun, CollectorResult, ResultStatus
from apps.core.models import EvidenceSource, FindingStatus, Severity
from apps.engagements.models import Assessment, AssessmentStatus
from apps.evidence.models import Evidence
from apps.findings.models import ScoreOverride
from apps.scoring.services import score_after_collection, score_engagement_now


@pytest.fixture
def collected(db, framework, tenant, engagement, admin_user, canonical_control):
    """A finished run whose evidence fails the test framework's one control."""
    run = CollectionRun.objects.create(tenant=tenant, triggered_by=admin_user, status="partial")
    result = CollectorResult.objects.create(
        run=run,
        collector_key="entra.mfa_coverage",
        service="graph",
        status=ResultStatus.OK,
        payload={"coverage_pct": 39.0, "total_users": 250},
    )
    Evidence.objects.create(
        tenant=tenant,
        canonical_control=canonical_control,
        source=EvidenceSource.COLLECTOR,
        collector_result=result,
        payload=result.payload,
        collected_at=timezone.now(),
        is_current=True,
    )
    assessment = Assessment.objects.create(
        engagement=engagement, framework=framework, tenant=tenant
    )
    return run, assessment


def test_a_pending_assessment_is_scored_once_collection_finishes(collected):
    run, assessment = collected
    score_after_collection(run)

    assessment.refresh_from_db()
    assert assessment.status == AssessmentStatus.COMPLETED
    assert assessment.collection_run == run
    assert assessment.findings.get().final_severity == Severity.HIGH


def test_a_run_with_no_evidence_scores_nothing(collected):
    run, assessment = collected
    run.results.update(status=ResultStatus.UNAUTHORISED)
    assert score_after_collection(run) == []
    assessment.refresh_from_db()
    assert assessment.status == AssessmentStatus.PENDING


def test_rescoring_keeps_a_consultants_override(collected, admin_user):
    _, assessment = collected
    score_engagement_now(assessment.engagement)
    finding = assessment.findings.get()
    ScoreOverride.objects.create(
        finding=finding,
        old_score=finding.final_score,
        new_score=100,
        old_severity=finding.final_severity,
        new_severity=Severity.INFO,
        reason="Compensating control confirmed on site.",
        overridden_by=admin_user,
    )

    score_engagement_now(assessment.engagement)

    finding.refresh_from_db()
    assert finding.machine_score == 40  # the machine still says what it says
    assert finding.final_score == 100  # and the person's judgement stands
    assert finding.final_severity == Severity.INFO
    assert finding.status == FindingStatus.PASSED


def test_score_now_button_scores_the_project(client, admin_user, collected):
    _, assessment = collected
    client.force_login(admin_user)
    response = client.post(reverse("engagements:score_now", args=[assessment.engagement.pk]))

    assert response.status_code == 302
    assessment.refresh_from_db()
    assert assessment.status == AssessmentStatus.COMPLETED


def test_unscored_project_offers_score_now_on_assess_and_report(client, admin_user, collected):
    _, assessment = collected
    client.force_login(admin_user)
    reference = assessment.engagement.reference
    assess = client.get(reverse("projects:assess", args=[reference])).content.decode()
    report = client.get(reverse("projects:report", args=[reference])).content.decode()
    assert "Not scored yet" in assess and "Score now" in assess
    assert "Nothing scored yet" in report
