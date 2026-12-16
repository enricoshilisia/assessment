"""The scoring engine. BUILD_PLAN §8.

Control → pillar (weighted mean) → assessment (weighted mean of pillars).
Blocking failures propagate: a failed blocking control caps its pillar at
"Not ready" regardless of other scores. This mirrors how the Microsoft tool
declares NOT READY on two critical gaps while most checks pass — an honest
posture verdict, not an average.
"""

from __future__ import annotations

import logging
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.catalog.models import ScoringModel
from apps.core.models import (
    Effort,
    EvidenceSource,
    FindingStatus,
    Level,
    Priority,
    Provenance,
    Severity,
    escalate,
)
from apps.evidence.models import Evidence
from apps.evidence.services import current_payloads
from apps.findings.models import Finding, LatentFinding
from apps.jurisdictions.models import JurisdictionRequirement

from .evaluator import ExpressionError, evaluate, evaluate_bool, render_template

logger = logging.getLogger(__name__)

NOT_READY = "Not ready"


# --------------------------------------------------------------------------
# Control scoring
# --------------------------------------------------------------------------


def score_control(control, payloads: dict[str, dict]) -> dict | None:
    """Apply a control's scoring rules to the collected payloads.

    Rules evaluate in order; first match wins (§5.4). Returns None when the
    control cannot be evaluated at all — a skipped collector, say — so the
    caller can mark it unassessed rather than silently scoring it zero.
    """
    payload = _payload_for(control, payloads)
    if payload is None:
        return None

    rules = list(control.scoring_rules.all())
    if not rules:
        return None

    unevaluated = 0
    for rule in rules:
        try:
            matched = evaluate_bool(rule.expression, payload)
        except ExpressionError as exc:
            logger.warning(
                "Control %s rule %s could not be evaluated: %s", control.code, rule.pk, exc
            )
            unevaluated += 1
            continue
        if matched:
            return {
                "status": _status_for(rule),
                "score": Decimal(str(rule.score)),
                "severity": rule.severity,
                "title": control.name,
                "observation": render_template(rule.finding_text, payload),
                "recommendation": render_template(
                    rule.recommendation or control.remediation, payload
                ),
                "rule": rule,
                "payload": payload,
            }

    # A failure condition that could not be tested has not been ruled out, so
    # the control is unassessed. Passing it would be a silent gap.
    if unevaluated:
        return None

    # No rule matched. That is a pass, not an absence of evidence: the rules
    # describe the failure conditions.
    return {
        "status": FindingStatus.PASSED,
        "score": Decimal("100"),
        "severity": Severity.INFO,
        "title": control.name,
        "observation": "No issue identified against this control.",
        "recommendation": "",
        "rule": None,
        "payload": payload,
    }


def _status_for(rule) -> str:
    """Severity decides pass or fail: rules mark a healthy state as informational."""
    if rule.outcome == FindingStatus.INVESTIGATE:
        return FindingStatus.INVESTIGATE
    return FindingStatus.PASSED if rule.severity == Severity.INFO else FindingStatus.FAILED


def licence_gap(control, payloads: dict[str, dict]) -> str | None:
    """Explain why a control cannot apply to this tenant, or None if it can.

    Only a positive reading of the licence inventory gates a control. When the
    SKU collector did not run the licence position is unknown, so the control is
    scored and any resulting gap surfaces through its own collector instead.
    """
    plans = control.service_plans
    if not plans:
        return None
    skus = payloads.get("graph.subscribed_skus")
    if skus is None:
        return None

    held = {
        plan
        for sku in skus.get("skus") or []
        if (sku.get("enabled") or 0) > 0
        for plan in sku.get("service_plans") or []
    }
    if held & set(plans):
        return None
    return (
        f"Not assessed — this control requires {control.minimum_licence}, and no active "
        f"subscription in the tenant includes it (service plans checked: "
        f"{', '.join(plans)}). The capability is absent rather than misconfigured."
    )


def _payload_for(control, payloads: dict[str, dict]) -> dict | None:
    """Resolve the payload a control should be scored against."""
    if control.evidence_source == EvidenceSource.COLLECTOR:
        return payloads.get(control.collector_key)

    if control.evidence_source == EvidenceSource.DERIVED:
        # Derived controls evaluate across several collector payloads (§8), so
        # they receive the whole set plus a flattened view of each.
        try:
            value = evaluate(control.derivation, {"collectors": payloads}, extra=payloads)
        except ExpressionError as exc:
            logger.warning("Derived control %s failed: %s", control.code, exc)
            return None
        return {"derived": value, "result": value, **payloads}

    if control.evidence_source == EvidenceSource.ASSERTION:
        # Assertions are stored per question (ConsultantAssertion.FIELDS), and
        # several frameworks can ask the same one, so a control names its
        # question as "assertion.<field_key>". Unanswered means not assessed.
        key = control.collector_key or f"assertion.{control.code}"
        return payloads.get(key if key.startswith("assertion.") else f"assertion.{key}")

    return None


# --------------------------------------------------------------------------
# Jurisdiction overlay
# --------------------------------------------------------------------------


def apply_jurisdiction(finding: Finding, country) -> Finding:
    """BUILD_PLAN §8.

    This is what makes an identical technical estate produce a different legal
    finding in Kenya and in Tanzania.
    """
    if finding.canonical_control_id is None:
        return finding

    requirement = (
        JurisdictionRequirement.objects.filter(
            canonical_id=finding.canonical_control_id, country=country, is_proposed=False
        )
        .select_related("regulation")
        .first()
    )
    if requirement is None:
        return finding

    # Investigate findings carry no score and are not failures, so they are
    # annotated with the obligation but never escalated.
    if (
        requirement.is_mandatory
        and finding.final_score is not None
        and finding.final_score < settings.PASS_THRESHOLD
    ):
        finding.final_severity = escalate(finding.final_severity)
        finding.is_blocking = True

    if finding.final_score is not None:
        finding.final_score = finding.final_score * requirement.weight_multiplier

    finding.jurisdiction_note = requirement.render_obligation()

    # A citation the practice has not verified recently is a credibility risk
    # (§15), so it is flagged inline rather than left to a separate report.
    if requirement.regulation and requirement.regulation.is_stale:
        finding.jurisdiction_note += (
            f" [Internal: {requirement.regulation.short_name} has not been verified "
            f"since {requirement.regulation.last_verified or 'ever'} — confirm before issue.]"
        )
    return finding


# --------------------------------------------------------------------------
# Roll-up
# --------------------------------------------------------------------------


def roll_up_pillar(pillar, findings: list[Finding]) -> dict:
    """Weighted mean across a pillar's controls, honouring blocking failures."""
    scored = [f for f in findings if f.final_score is not None]
    if not scored:
        return {"score": None, "verdict": "Not assessed", "finding_count": 0, "is_blocked": False}

    blocked = any(f.is_blocking and float(f.final_score) < settings.PASS_THRESHOLD for f in scored)

    total_weight = sum(Decimal(str(f.control.weight)) for f in scored)
    weighted = sum(Decimal(str(f.final_score)) * Decimal(str(f.control.weight)) for f in scored)
    score = (weighted / total_weight) if total_weight else Decimal("0")

    model = pillar.effective_scoring_model
    return {
        "score": round(score, 2),
        "verdict": _verdict(score, model, blocked),
        "finding_count": len(scored),
        "is_blocked": blocked,
        "critical_count": sum(1 for f in scored if f.final_severity == Severity.CRITICAL),
        "high_count": sum(1 for f in scored if f.final_severity == Severity.HIGH),
    }


def _verdict(score: Decimal, model: str, blocked: bool) -> str:
    if blocked:
        # A blocking failure caps the pillar regardless of the average (§8).
        return NOT_READY
    value = float(score)
    if model == ScoringModel.MATURITY_5:
        level = max(1, min(5, round(value / 20)))
        return f"Level {level}"
    if model == ScoringModel.PASS_FAIL_BLOCKING:
        return "Pass" if value >= settings.PASS_THRESHOLD else "Fail"
    if value >= 85:
        return "Strong"
    if value >= settings.PASS_THRESHOLD:
        return "Adequate"
    if value >= 40:
        return "Weak"
    return NOT_READY


def roll_up_assessment(assessment, pillar_results: dict) -> dict:
    """Weighted mean of pillars. Any blocked pillar blocks the assessment."""
    usable = {
        pillar: result for pillar, result in pillar_results.items() if result["score"] is not None
    }
    if not usable:
        return {"score": None, "verdict": "Not assessed", "maturity_level": ""}

    blocked = any(result["is_blocked"] for result in usable.values())
    total_weight = sum(Decimal(str(p.weight)) for p in usable)
    weighted = sum(Decimal(str(r["score"])) * Decimal(str(p.weight)) for p, r in usable.items())
    score = (weighted / total_weight) if total_weight else Decimal("0")

    model = assessment.framework.scoring_model
    maturity = ""
    if model in (ScoringModel.MATURITY_5, ScoringModel.COMPOSITE):
        maturity = f"Level {max(1, min(5, round(float(score) / 20)))}"

    return {
        "score": round(score, 2),
        "verdict": _verdict(score, model, blocked),
        "maturity_level": maturity,
    }


# --------------------------------------------------------------------------
# Orchestration
# --------------------------------------------------------------------------


@transaction.atomic
def score_assessment(assessment) -> dict:
    """Score one assessment end to end. Idempotent — safe to re-run (§9 Phase 4)."""
    from apps.engagements.models import AssessmentStatus

    assessment.status = AssessmentStatus.SCORING
    assessment.started_at = assessment.started_at or timezone.now()
    assessment.save(update_fields=["status", "started_at", "updated_at"])

    tenant = assessment.tenant
    payloads = current_payloads(tenant)
    payloads.update(_assertion_payloads(assessment.engagement))

    country = assessment.engagement.country
    evidence_by_key = _evidence_index(tenant)

    pillar_results: dict = {}
    for pillar in assessment.pillars_in_scope:
        findings: list[Finding] = []
        for control in pillar.controls.prefetch_related(
            "scoring_rules", "canonical_mappings__canonical"
        ):
            gap = licence_gap(control, payloads)
            if gap:
                _record_unscored(assessment, control, FindingStatus.NOT_LICENSED, gap)
                continue

            outcome = score_control(control, payloads)
            if outcome is None:
                # Never a silent gap (§13.6): an unassessed control is recorded
                # as such rather than omitted or scored zero.
                _record_unscored(
                    assessment,
                    control,
                    FindingStatus.NOT_ASSESSED,
                    "Not assessed — the evidence this control depends on was not "
                    "collected. See the collection run for the reason.",
                )
                continue

            finding = _build_finding(assessment, control, outcome, evidence_by_key)
            finding = apply_jurisdiction(finding, country)
            _reapply_override(finding)
            finding.save()
            findings.append(finding)

        pillar_results[pillar] = roll_up_pillar(pillar, findings)

    summary = roll_up_assessment(assessment, pillar_results)
    assessment.overall_score = summary["score"]
    assessment.verdict = summary["verdict"]
    assessment.maturity_level = summary["maturity_level"]
    assessment.status = AssessmentStatus.COMPLETED
    assessment.completed_at = timezone.now()
    assessment.save(
        update_fields=[
            "overall_score",
            "verdict",
            "maturity_level",
            "status",
            "completed_at",
            "updated_at",
        ]
    )

    detect_latent_findings(tenant, assessment)

    return {
        "assessment_id": assessment.pk,
        "score": float(summary["score"]) if summary["score"] is not None else None,
        "verdict": summary["verdict"],
        "pillars": {
            pillar.code: {
                **result,
                "score": float(result["score"]) if result["score"] is not None else None,
            }
            for pillar, result in pillar_results.items()
        },
    }


def _reapply_override(finding: Finding) -> None:
    """Keep a consultant's override when the machine re-scores (§2.6).

    Re-scoring refreshes the machine score from newer evidence, but the
    override is a person's recorded judgement with a reason in the audit trail;
    silently replacing it would make that record a lie. The latest override
    wins, after the jurisdiction overlay, so it remains the final word.
    """
    latest = finding.overrides.order_by("-created_at").first()
    if latest is None:
        return
    finding.final_score = latest.new_score
    finding.final_severity = latest.new_severity
    if finding.status in (FindingStatus.INVESTIGATE, FindingStatus.PASSED, FindingStatus.FAILED):
        finding.status = (
            FindingStatus.PASSED if latest.new_severity == Severity.INFO else FindingStatus.FAILED
        )


def _record_unscored(assessment, control, status: str, observation: str) -> None:
    Finding.objects.update_or_create(
        assessment=assessment,
        control=control,
        defaults={
            "canonical_control": control.canonical_control,
            "status": status,
            "title": control.name,
            "observation": observation,
            "recommendation": "",
            "machine_score": None,
            "final_score": None,
            "final_severity": Severity.INFO,
            "provenance": Provenance.VERIFIED,
            "user_impact": control.user_impact,
            "is_blocking": False,
        },
    )


def _build_finding(assessment, control, outcome, evidence_by_key) -> Finding:
    canonical = control.canonical_control
    investigate = outcome["status"] == FindingStatus.INVESTIGATE
    finding, _ = Finding.objects.update_or_create(
        assessment=assessment,
        control=control,
        defaults={
            "canonical_control": canonical,
            "evidence": evidence_by_key.get(canonical.code) if canonical else None,
            "status": outcome["status"],
            "machine_score": outcome["score"],
            "machine_severity": outcome["severity"],
            # An investigate finding is a question for a consultant, not a
            # measurement, so it stays out of the roll-up until someone decides.
            "final_score": None if investigate else outcome["score"],
            "final_severity": outcome["severity"],
            "provenance": _provenance_for(control),
            "title": outcome["title"],
            "observation": outcome["observation"],
            "recommendation": outcome["recommendation"],
            "priority": _priority_for(outcome["severity"]),
            "effort": _effort_for(control),
            "user_impact": control.user_impact,
            "is_blocking": False,
        },
    )
    return finding


def _effort_for(control) -> str:
    if control.implementation_cost == Level.LOW:
        return Effort.QUICK
    return Effort.PROJECT


def _provenance_for(control) -> str:
    """BUILD_PLAN §1.3. Most assessment reports do not make this distinction."""
    if control.evidence_source == EvidenceSource.ASSERTION:
        return Provenance.STATED
    if control.evidence_source == EvidenceSource.DERIVED:
        return Provenance.INFERRED
    return Provenance.VERIFIED


def _priority_for(severity: str) -> str:
    return {
        Severity.CRITICAL: Priority.P1,
        Severity.HIGH: Priority.P2,
        Severity.MEDIUM: Priority.P3,
    }.get(severity, Priority.P4)


def _evidence_index(tenant) -> dict:
    return {
        record.canonical_control.code: record
        for record in Evidence.objects.filter(
            tenant=tenant, is_current=True, canonical_control__isnull=False
        ).select_related("canonical_control")
    }


def _assertion_payloads(engagement) -> dict:
    from apps.evidence.models import ConsultantAssertion

    return {
        f"assertion.{a.field_key}": a.to_payload()
        for a in ConsultantAssertion.objects.filter(engagement=engagement)
    }


# --------------------------------------------------------------------------
# Latent findings — BUILD_PLAN §9c
# --------------------------------------------------------------------------


def detect_latent_findings(tenant, assessment) -> list[LatentFinding]:
    """Score canonical controls no current assessment covers.

    Because collection is framework-agnostic (§2.4), every run produces evidence
    for canonical controls outside scope. Those gaps are recorded here and
    excluded from every report — they exist to be surfaced on the engagement
    screen and the portfolio dashboard.
    """
    covered = set(
        Finding.objects.filter(assessment__engagement__customer=tenant.customer)
        .exclude(canonical_control=None)
        .values_list("canonical_control__code", flat=True)
    )

    created: list[LatentFinding] = []
    uncovered = (
        Evidence.objects.filter(tenant=tenant, is_current=True, canonical_control__isnull=False)
        .exclude(canonical_control__code__in=covered)
        .select_related("canonical_control")
    )

    for record in uncovered:
        severity, observation = _assess_latent(record)
        if severity is None:
            continue
        latent, was_created = LatentFinding.objects.get_or_create(
            tenant=tenant,
            canonical_control=record.canonical_control,
            evidence=record,
            defaults={"severity": severity, "observation": observation},
        )
        if was_created:
            created.append(latent)

    logger.info("Detected %d latent findings for %s", len(created), tenant)
    return created


#: Heuristics for evidence that no framework in scope has a rule for. Kept
#: deliberately conservative: a latent finding that turns out to be noise
#: undermines the cross-sell prompt it exists to feed.
_LATENT_SIGNALS = [
    (
        "cross_border_replicated",
        Severity.HIGH,
        "Storage accounts replicate across a national border, and no assessment in scope "
        "covers data residency.",
    ),
    (
        "admins_without_mfa",
        Severity.CRITICAL,
        "Administrator accounts without MFA were observed but fall outside the assessed scope.",
    ),
    ("insecure_transport_count", Severity.MEDIUM, "Storage accounts permit unencrypted transport."),
    (
        "without_purge_protection",
        Severity.MEDIUM,
        "Key Vaults lack purge protection, so keys could be permanently destroyed.",
    ),
    ("publicly_accessible", Severity.HIGH, "Key Vaults are reachable from the public internet."),
    ("not_enforced_count", Severity.MEDIUM, "Policy assignments exist but are set to not enforce."),
]


def _assess_latent(evidence_record) -> tuple[str | None, str]:
    payload = evidence_record.payload or {}
    for key, severity, message in _LATENT_SIGNALS:
        value = payload.get(key)
        if isinstance(value, (int, float)) and value > 0:
            return severity, f"{message} Observed count: {value}."
    return None, ""
