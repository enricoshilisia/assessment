"""Usage run orchestration."""

from __future__ import annotations

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task
def build_usage_run(collection_run_id: int, period: str = "D30") -> dict:
    """Derive a UsageRun from a finished collection.

    Chained after a collection rather than fused into it: usage is collected on
    a different cadence from a security assessment, and one must be repeatable
    without the other.
    """
    from apps.collectors.models import CollectionRun

    from .services import build_usage_run as build

    collection_run = CollectionRun.objects.get(pk=collection_run_id)
    run = build(collection_run, period=period)

    logger.info(
        "Usage run %s: %d licensed, %d reclaimable.",
        run.pk,
        run.licensed_users,
        run.reclaimable_seats,
    )
    return {
        "usage_run_id": run.pk,
        "licensed_users": run.licensed_users,
        "reclaimable_seats": run.reclaimable_seats,
        "names_concealed": run.names_concealed,
    }


@shared_task
def refresh_savings(usage_run_id: int) -> dict:
    """Recompute the saving after a consultant enters or changes a price."""
    from .models import UsageRun
    from .services import recompute_savings

    run = recompute_savings(UsageRun.objects.get(pk=usage_run_id))
    return {
        "usage_run_id": run.pk,
        "estimated_annual_saving": str(run.estimated_annual_saving)
        if run.estimated_annual_saving is not None
        else None,
    }
