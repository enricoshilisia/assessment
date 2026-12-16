"""When assessments get scored.

Collection gathers evidence; scoring turns it into findings, and reports are
built from findings. Nothing used to connect the two, so an assessment sat at
"Pending" after a successful collection and no report could be generated.

Scoring reads the tenant's current evidence, is idempotent, and keeps
consultant overrides (engine._reapply_override), so re-running it is safe.
"""

from __future__ import annotations

import logging

from django.db.models import Q

from apps.engagements.models import Assessment, AssessmentStatus

from .engine import score_assessment

logger = logging.getLogger(__name__)


def score_assessments(assessments) -> list[dict]:
    """Score each assessment; one failure never stops the rest."""
    results = []
    for assessment in assessments.select_related("framework", "tenant", "engagement__country"):
        try:
            results.append(score_assessment(assessment))
        except Exception as exc:
            logger.exception("Scoring failed for assessment %s", assessment.pk)
            Assessment.objects.filter(pk=assessment.pk).update(status=AssessmentStatus.FAILED)
            results.append({"assessment_id": assessment.pk, "error": str(exc)})
    return results


def score_engagement_now(engagement) -> list[dict]:
    """Score every assessment on a project against the latest evidence."""
    return score_assessments(engagement.assessments.all())


def score_after_collection(run) -> list[dict]:
    """Score what this run was collected for, as soon as its evidence exists.

    Covers assessments tied to this run and any on the tenant never scored. An
    assessment already scored from an earlier run is left alone: a consultant
    re-scores it deliberately, with Score now, rather than having a delivered
    picture change underneath them.
    """
    if not run.results.filter(status="ok").exists():
        return []
    assessments = Assessment.objects.filter(tenant=run.tenant).filter(
        Q(collection_run=run) | Q(status=AssessmentStatus.PENDING)
    )
    assessments.filter(collection_run__isnull=True).update(collection_run=run)
    return score_assessments(assessments)
