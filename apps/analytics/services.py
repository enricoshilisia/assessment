"""Portfolio and gap analysis queries. BUILD_PLAN §9b, §12."""

from __future__ import annotations

from django.conf import settings
from django.db.models import Avg, Count, Q

from apps.core.models import Severity
from apps.engagements.models import Assessment, AssessmentStatus, Engagement, EngagementStatus
from apps.findings.models import Finding, LatentFinding
from apps.taxonomy.models import CanonicalControl

FAILING_SEVERITIES = [Severity.CRITICAL, Severity.HIGH]


def overview() -> dict:
    """The §9a CPS overview panel."""
    from apps.customers.models import Customer
    from apps.reporting.models import Report, ReportStatus

    return {
        "customers_total": Customer.objects.filter(is_active=True).count(),
        "customers_assessed": Customer.objects.filter(
            engagements__assessments__status=AssessmentStatus.COMPLETED
        )
        .distinct()
        .count(),
        "engagements_by_status": dict(
            Engagement.objects.values_list("status")
            .annotate(n=Count("id"))
            .values_list("status", "n")
        ),
        "engagements_active": Engagement.objects.exclude(
            status__in=[EngagementStatus.DELIVERED, EngagementStatus.ARCHIVED]
        ).count(),
        "assessments_completed": Assessment.objects.filter(
            status=AssessmentStatus.COMPLETED
        ).count(),
        "reports_awaiting_approval": Report.objects.filter(status=ReportStatus.IN_REVIEW).count(),
        "open_critical_findings": Finding.objects.filter(
            final_severity=Severity.CRITICAL, is_resolved=False
        ).count(),
    }


def gap_prevalence(*, country=None, industry=None, size_band=None, limit=25) -> list[dict]:
    """Share of assessed customers failing each canonical control (§9b).

    This is the §12 query, expressed through the ORM. It reads
    ``Finding.canonical_control`` directly — the denormalised column exists
    precisely so this does not join through ControlMapping on every load.
    """
    findings = Finding.objects.filter(assessment__status=AssessmentStatus.COMPLETED)
    if country:
        findings = findings.filter(assessment__engagement__country=country)
    if industry:
        findings = findings.filter(assessment__engagement__customer__industry=industry)
    if size_band:
        findings = findings.filter(assessment__engagement__customer__size_band=size_band)

    rows = (
        findings.exclude(canonical_control=None)
        .values(
            "canonical_control__code", "canonical_control__name", "canonical_control__domain__code"
        )
        .annotate(
            assessed_customers=Count("assessment__engagement__customer", distinct=True),
            failing_customers=Count(
                "assessment__engagement__customer",
                filter=Q(final_severity__in=FAILING_SEVERITIES),
                distinct=True,
            ),
            mean_score=Avg("final_score"),
        )
    )

    results = []
    for row in rows:
        assessed = row["assessed_customers"] or 0
        failing = row["failing_customers"] or 0
        results.append(
            {
                "code": row["canonical_control__code"],
                "name": row["canonical_control__name"],
                "domain": row["canonical_control__domain__code"],
                "assessed_customers": assessed,
                "failing_customers": failing,
                "prevalence_pct": round(failing / assessed * 100, 1) if assessed else 0.0,
                "mean_score": round(row["mean_score"], 1) if row["mean_score"] else None,
            }
        )

    results.sort(key=lambda r: r["prevalence_pct"], reverse=True)
    return results[:limit]


def benchmark(canonical_code: str, *, country=None, industry=None, size_band=None) -> dict | None:
    """A peer-group comparison, or None if the sample is too small.

    Aggregate only; minimum n=5; never name customers (§12, §16).
    """
    findings = Finding.objects.filter(
        assessment__status=AssessmentStatus.COMPLETED,
        canonical_control__code=canonical_code,
    )
    if country:
        findings = findings.filter(assessment__engagement__country=country)
    if industry:
        findings = findings.filter(assessment__engagement__customer__industry=industry)
    if size_band:
        findings = findings.filter(assessment__engagement__customer__size_band=size_band)

    sample = findings.values("assessment__engagement__customer").distinct().count()
    if sample < settings.BENCHMARK_MIN_SAMPLE:
        return None

    return {
        "canonical_code": canonical_code,
        "n": sample,  # always displayed alongside the figure
        "median_score": findings.aggregate(v=Avg("final_score"))["v"],
        "failing_pct": round(
            findings.filter(final_severity__in=FAILING_SEVERITIES)
            .values("assessment__engagement__customer")
            .distinct()
            .count()
            / sample
            * 100,
            1,
        ),
    }


def adjacent_findings(customer) -> dict:
    """The §9c adjacent findings panel.

    Findings and latent findings for this customer from other assessments and
    prior engagements, grouped by canonical domain — the specific requirement
    that, while working one engagement, gaps outside the current report become
    visible.
    """
    latent = (
        LatentFinding.objects.filter(
            tenant__customer=customer, dismissed_by__isnull=True, promoted_to__isnull=True
        )
        .select_related("canonical_control__domain")
        .order_by("-severity", "-detected_at")
    )

    by_domain: dict[str, list] = {}
    for item in latent:
        by_domain.setdefault(item.canonical_control.domain.code, []).append(item)

    return {
        "latent_by_domain": by_domain,
        "latent_total": latent.count(),
        "latent_critical": latent.filter(severity=Severity.CRITICAL).count(),
        "latent_high": latent.filter(severity=Severity.HIGH).count(),
        "unassessed_domains": _unassessed_domains(customer),
    }


def _unassessed_domains(customer) -> list[str]:
    """Canonical domains the customer has never been assessed against."""
    assessed = set(
        Finding.objects.filter(assessment__engagement__customer=customer)
        .exclude(canonical_control=None)
        .values_list("canonical_control__domain__code", flat=True)
    )
    all_domains = set(CanonicalControl.objects.values_list("domain__code", flat=True).distinct())
    return sorted(all_domains - assessed)


def cross_sell_prompt(customer) -> dict | None:
    """ "This customer shows 4 unassessed critical gaps in Data Protection." (§9c)"""
    adjacent = adjacent_findings(customer)
    critical_and_high = adjacent["latent_critical"] + adjacent["latent_high"]
    if not critical_and_high:
        return None

    top_domain = max(
        adjacent["latent_by_domain"].items(),
        key=lambda item: sum(1 for f in item[1] if f.severity in FAILING_SEVERITIES),
        default=(None, []),
    )
    if top_domain[0] is None:
        return None

    return {
        "customer": customer,
        "domain": top_domain[0],
        "count": len(top_domain[1]),
        "severity_count": critical_and_high,
        "message": (
            f"{customer.name} shows {critical_and_high} unassessed critical or high-severity "
            f"gaps, concentrated in {top_domain[0]}. Propose an assessment?"
        ),
    }
