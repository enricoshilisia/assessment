"""Scoring tasks. BUILD_PLAN §9 Phase 4 — idempotent recalculation."""

import logging

from celery import shared_task

from apps.engagements.models import Assessment

logger = logging.getLogger(__name__)


@shared_task
def score_assessment_task(assessment_id: int) -> dict:
    from .engine import score_assessment

    assessment = Assessment.objects.select_related(
        "framework", "tenant", "engagement__country"
    ).get(pk=assessment_id)
    result = score_assessment(assessment)

    # Dashboard aggregates are refreshed on demand after any assessment
    # completes, not only on the nightly beat (§12).
    from apps.analytics.tasks import refresh_portfolio_snapshot

    refresh_portfolio_snapshot.delay()
    return result


@shared_task
def score_engagement(engagement_id: int) -> list[dict]:
    """Score every assessment on an engagement from one collection run (§2.4)."""
    from .engine import score_assessment

    results = []
    assessments = Assessment.objects.filter(engagement_id=engagement_id).select_related(
        "framework", "tenant", "engagement__country"
    )
    for assessment in assessments:
        try:
            results.append(score_assessment(assessment))
        except Exception:
            logger.exception("Scoring failed for assessment %s", assessment.pk)
            results.append({"assessment_id": assessment.pk, "error": True})
    return results
