"""Materialised dashboard aggregates. BUILD_PLAN §12."""

import logging

from celery import shared_task
from django.db.models import Avg, Count, Q

from apps.core.models import Severity
from apps.engagements.models import AssessmentStatus
from apps.findings.models import Finding
from apps.taxonomy.models import CanonicalControl

from .models import PortfolioSnapshot

logger = logging.getLogger(__name__)

FAILING = [Severity.CRITICAL, Severity.HIGH]


@shared_task
def refresh_portfolio_snapshot() -> dict:
    """Recompute portfolio aggregates.

    Runs nightly on beat and on demand after any assessment completes. The
    dashboard reads these rows rather than computing live, because live
    aggregation stops being viable past roughly 50 customers (§12).
    """
    rows = (
        Finding.objects.filter(assessment__status=AssessmentStatus.COMPLETED)
        .exclude(canonical_control=None)
        .values("canonical_control")
        .annotate(
            assessed=Count("assessment__engagement__customer", distinct=True),
            failing=Count(
                "assessment__engagement__customer",
                filter=Q(final_severity__in=FAILING),
                distinct=True,
            ),
            criticals=Count("id", filter=Q(final_severity=Severity.CRITICAL)),
            highs=Count("id", filter=Q(final_severity=Severity.HIGH)),
            mean=Avg("final_score"),
        )
    )

    written = 0
    for row in rows:
        PortfolioSnapshot.objects.update_or_create(
            canonical_control_id=row["canonical_control"],
            country=None,
            industry=None,
            size_band="",
            defaults={
                "assessed_customers": row["assessed"] or 0,
                "failing_customers": row["failing"] or 0,
                "critical_count": row["criticals"] or 0,
                "high_count": row["highs"] or 0,
                "mean_score": row["mean"],
            },
        )
        written += 1

    logger.info("Refreshed %d portfolio snapshot rows.", written)
    return {"rows": written, "canonical_controls": CanonicalControl.objects.count()}
