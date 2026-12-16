"""Celery tasks for collection. BUILD_PLAN §7, §13.3.

Collection runs take minutes and hit rate-limited APIs, so they never run in the
request cycle. The PowerShell sidecar has its own queue (see CELERY_TASK_ROUTES)
so a hung Connect-IPPSSession cannot block Graph collection.
"""

from __future__ import annotations

import logging

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from .models import CollectionRun, CollectorResult, RunStatus

logger = logging.getLogger(__name__)


def workers_available(timeout: float = 1.0) -> bool | None:
    """Whether any Celery worker is consuming.

    Returns None when the broker itself cannot be reached, which is a different
    problem from "the broker is fine but nobody is listening".

    Without this check a queued run is indistinguishable from a running one:
    the request returns instantly, the run sits at 'queued' forever, and the
    progress panel polls an empty result set. Eager mode hid this by running
    the task inside the request — which is why collection appeared to hang the
    browser instead.
    """
    from config.celery import app

    if settings.CELERY_TASK_ALWAYS_EAGER:
        return True
    try:
        return bool(app.control.ping(timeout=timeout))
    except Exception as exc:
        logger.warning("Could not reach the Celery broker: %s", exc.__class__.__name__)
        return None


@shared_task(bind=True, max_retries=2, default_retry_delay=60)
def execute_collection_run(self, run_id: int) -> dict:
    """Run every in-scope collector against the tenant."""
    from .runner import execute_run

    run = CollectionRun.objects.select_related("tenant", "consent").get(pk=run_id)
    run.celery_task_id = self.request.id or ""
    run.save(update_fields=["celery_task_id", "updated_at"])

    try:
        execute_run(run)
    except Exception as exc:
        logger.exception("Collection run %s failed outright", run_id)
        run.status = RunStatus.FAILED
        run.finished_at = timezone.now()
        run.summary = {**run.summary, "fatal_error": f"{exc.__class__.__name__}: {exc}"}
        run.save(update_fields=["status", "finished_at", "summary", "updated_at"])
        raise

    return {"run_id": run.pk, "status": run.status, **run.progress}


@shared_task(bind=True, max_retries=1)
def run_powershell_collector(self, run_id: int, collector_key: str) -> dict:
    """Execute one sidecar collector on the dedicated queue (§13.3)."""
    from .registry import get_collector
    from .runner import _persist

    run = CollectionRun.objects.select_related("tenant", "consent").get(pk=run_id)
    collector = get_collector(collector_key)
    result = collector.run(run.consent or run.tenant.active_consent, run.tenant)
    _persist(run, result)
    return {"run_id": run_id, "collector_key": collector_key, "status": result["status"]}


@shared_task
def run_health_check(tenant_id: int) -> dict:
    """Pre-flight probe of all three auth tiers (§13.6)."""
    from apps.customers.models import CustomerTenant

    from .runner import run_health_checks

    tenant = CustomerTenant.objects.get(pk=tenant_id)
    checks = run_health_checks(tenant)
    return {
        "tenant_id": tenant_id,
        "checks": [
            {"tier": c.auth_tier, "service": c.service, "reachable": c.is_reachable} for c in checks
        ],
    }


@shared_task
def purge_raw_payloads() -> dict:
    """Drop raw responses past the retention window. BUILD_PLAN §7.

    Only ``raw_response`` is cleared. The derived ``payload`` is what scoring
    and the evidence annex read, so purging costs nothing analytically while
    materially reducing how much client data is held.
    """
    cutoff = timezone.now() - timezone.timedelta(days=settings.RAW_PAYLOAD_RETENTION_DAYS)
    purged = CollectorResult.objects.filter(
        collected_at__lt=cutoff, raw_response__isnull=False
    ).update(raw_response=None)
    logger.info("Purged raw responses from %d collector results older than %s", purged, cutoff)
    return {"purged": purged, "cutoff": cutoff.isoformat()}
