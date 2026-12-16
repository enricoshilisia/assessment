"""Scoring engine and the jurisdiction overlay.

BUILD_PLAN §9 Phase 4 exit criteria: "a Kenya engagement shows higher severity on
a data-residency control than an identical engagement in a country without a
localisation requirement."
"""

import pytest
from django.utils import timezone

from apps.collectors.models import CollectionRun, CollectorResult, ResultStatus
from apps.core.models import EvidenceSource, Severity
from apps.engagements.models import Assessment, AssessmentStatus, Engagement
from apps.evidence.models import Evidence
from apps.jurisdictions.models import JurisdictionRequirement
from apps.scoring.engine import score_assessment, score_control


@pytest.fixture
def scored_setup(db, framework, tenant, engagement, consultant, canonical_control):
    """A collection run whose payload fails the framework's single control."""
    run = CollectionRun.objects.create(tenant=tenant, triggered_by=consultant)
    result = CollectorResult.objects.create(
        run=run,
        collector_key="entra.mfa_coverage",
        service="graph",
        status=ResultStatus.OK,
        payload={"coverage_pct": 39.0, "total_users": 250, "admins_without_mfa": 3},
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
        engagement=engagement, framework=framework, tenant=tenant, collection_run=run
    )
    return assessment


def test_score_control_applies_the_first_matching_rule(framework):
    control = framework.pillars.first().controls.first()
    outcome = score_control(control, {"entra.mfa_coverage": {"coverage_pct": 39.0}})

    assert outcome["severity"] == Severity.HIGH
    assert outcome["score"] == 40
    assert "39.0%" in outcome["observation"]


def test_score_control_passes_when_no_rule_matches(framework):
    """Rules describe failure conditions; no match is a pass, not an absence."""
    control = framework.pillars.first().controls.first()
    outcome = score_control(control, {"entra.mfa_coverage": {"coverage_pct": 99.0}})

    assert outcome["score"] == 100
    assert outcome["severity"] == Severity.INFO


def test_score_control_returns_none_when_the_collector_was_skipped(framework):
    """An unassessed control must not be silently scored zero."""
    control = framework.pillars.first().controls.first()
    assert score_control(control, {}) is None


def test_scoring_an_assessment_produces_findings(scored_setup):
    result = score_assessment(scored_setup)

    scored_setup.refresh_from_db()
    assert scored_setup.status == AssessmentStatus.COMPLETED
    assert scored_setup.overall_score == 40
    assert result["verdict"] == "Weak"

    finding = scored_setup.findings.get()
    assert finding.final_severity == Severity.HIGH
    assert finding.machine_score == 40
    assert finding.provenance == "verified"


def test_scoring_is_idempotent(scored_setup):
    score_assessment(scored_setup)
    score_assessment(scored_setup)

    assert scored_setup.findings.count() == 1


def test_unassessed_control_is_recorded_not_omitted(db, framework, tenant, engagement):
    """BUILD_PLAN §13.6 — never a silent gap."""
    assessment = Assessment.objects.create(
        engagement=engagement, framework=framework, tenant=tenant
    )
    score_assessment(assessment)

    finding = assessment.findings.get()
    assert finding.final_score is None
    assert "Not assessed" in finding.observation


def test_kenya_requirement_escalates_where_another_country_does_not(
    scored_setup,
    framework,
    canonical_control,
    kenya,
    tanzania,
    customer,
    consultant,
    tenant,
):
    """The Phase 4 exit criteria, expressed as a test.

    Identical technical evidence, identical framework — only the engagement's
    country differs, and only Kenya carries a mandatory obligation.
    """
    JurisdictionRequirement.objects.create(
        canonical=canonical_control,
        country=kenya,
        obligation="Strong authentication is required for systems processing personal data.",
        citation="Data Protection Act 2019, s.41",
        is_mandatory=True,
        weight_multiplier=1.0,
    )

    score_assessment(scored_setup)
    kenyan_finding = scored_setup.findings.get()

    tz_engagement = Engagement.objects.create(
        customer=customer,
        title="Same assessment, Tanzania",
        country=tanzania,
        lead=consultant,
    )
    tz_assessment = Assessment.objects.create(
        engagement=tz_engagement, framework=framework, tenant=tenant
    )
    score_assessment(tz_assessment)
    tz_finding = tz_assessment.findings.get()

    # Kenya escalates high → critical and blocks; Tanzania has no such rule.
    assert kenyan_finding.final_severity == Severity.CRITICAL
    assert kenyan_finding.is_blocking is True
    assert "Data Protection Act 2019" in kenyan_finding.jurisdiction_note

    assert tz_finding.final_severity == Severity.HIGH
    assert tz_finding.is_blocking is False
    assert tz_finding.jurisdiction_note == ""


def test_blocking_failure_caps_the_pillar_verdict(scored_setup, canonical_control, kenya):
    """§8 — a blocking failure is an honest posture verdict, not an average."""
    JurisdictionRequirement.objects.create(
        canonical=canonical_control,
        country=kenya,
        obligation="Mandatory.",
        is_mandatory=True,
        weight_multiplier=1.0,
    )
    result = score_assessment(scored_setup)

    assert result["verdict"] == "Not ready"
