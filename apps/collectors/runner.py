"""Collection run orchestration. BUILD_PLAN §7 "Runner behaviour".

- Collectors run concurrently within a service, sequentially across services
- A failed collector marks its result and the run continues — never abort
  everything because Purview lacked a role
- Tier degradation: if an auth tier is unavailable, its collectors are marked
  skipped with the reason, and the report states which sections were not
  assessed. Never a silent gap
- Every result timestamped and attributed to the run
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed

from django.db import close_old_connections
from django.utils import timezone

from .models import CollectionRun, CollectorResult, ResultStatus, RunControl, RunStatus
from .registry import all_collectors, autodiscover

logger = logging.getLogger(__name__)

#: Graph and ARM both rate-limit; more than this in flight per service is
#: counter-productive. AzGovViz defaults to 5 for the same reason (§7.2).
MAX_CONCURRENCY_PER_SERVICE = 5


def collectors_in_scope(scope: dict | None) -> list:
    """Resolve the requested scope to a concrete collector list.

    An empty scope means everything — collection is framework-agnostic by
    design (§2.4), and narrowing it is the exception rather than the rule.
    """
    autodiscover()
    collectors = all_collectors()
    if not scope:
        return collectors

    if keys := scope.get("collector_keys"):
        wanted = set(keys)
        return [c for c in collectors if c.key in wanted]
    if wanted_services := scope.get("services"):
        wanted = set(wanted_services)
        return [c for c in collectors if c.service in wanted]
    if tiers := scope.get("auth_tiers"):
        wanted = set(tiers)
        return [c for c in collectors if c.auth_tier in wanted]
    return collectors


def execute_run(run: CollectionRun) -> CollectionRun:
    """Run every in-scope collector against the tenant and record the results."""
    run.status = RunStatus.RUNNING
    run.started_at = timezone.now()
    collectors = collectors_in_scope(run.scope)
    run.summary = {**run.summary, "expected_collectors": len(collectors)}
    run.save(update_fields=["status", "started_at", "summary", "updated_at"])

    consent = run.consent or run.tenant.active_consent
    tenant = run.tenant

    if consent is None:
        # Without consent nothing is reachable. Record that against every
        # collector rather than failing opaquely, so the UI shows why.
        _record_all_skipped(
            run,
            collectors,
            "No active admin consent for this tenant. Send a consent link first.",
        )
        run.finalise()
        return run

    by_service: dict[str, list] = defaultdict(list)
    for collector in collectors:
        by_service[collector.service].append(collector)

    # Sequential across services so one throttled service does not starve the
    # others; concurrent within a service to keep total wall time down.
    for service, service_collectors in by_service.items():
        logger.info("Run %s: %s (%d collectors)", run.pk, service, len(service_collectors))
        _run_service(run, consent, tenant, service_collectors)

    run.summary = {**run.summary, **_summarise(run)}
    run.save(update_fields=["summary", "updated_at"])
    run.finalise()

    _post_process(run)
    return run


def _run_service(run, consent, tenant, collectors: Iterable) -> None:
    collectors = list(collectors)
    workers = min(MAX_CONCURRENCY_PER_SERVICE, len(collectors)) or 1

    def _execute(collector):
        # Each thread gets its own DB connection; without this, threads inherit
        # a connection they must not share and Django raises intermittently.
        close_old_connections()
        try:
            if not checkpoint(run.pk):
                return _stopped_result(collector)
            return collector.run(consent, tenant)
        finally:
            close_old_connections()

    # Persist each result as its collector finishes, not once the whole service
    # has: the progress panel polls these rows, and a slow service (the Purview
    # sidecar alone takes about a minute) otherwise shows nothing until it ends.
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_execute, collector) for collector in collectors]
        for future in as_completed(futures):
            _persist(run, future.result())


#: How often a paused run checks whether it has been resumed or stopped.
PAUSE_POLL_SECONDS = 2


def checkpoint(run_id: int) -> bool:
    """Honour pause and stop between collectors. False means do not start.

    Called before each collector starts, never during one. Also the run's
    heartbeat: touching updated_at here is what lets a run whose process has
    died be told apart from one that is merely slow (CollectionRun.is_orphaned).
    """
    runs = CollectionRun.objects.filter(pk=run_id)
    while True:
        control = runs.values_list("control", flat=True).first()
        if control == RunControl.STOP:
            return False
        if control == RunControl.PAUSE:
            runs.exclude(status=RunStatus.PAUSED).update(status=RunStatus.PAUSED)
            runs.update(updated_at=timezone.now())
            time.sleep(PAUSE_POLL_SECONDS)
            continue
        runs.filter(status=RunStatus.PAUSED).update(status=RunStatus.RUNNING)
        runs.update(updated_at=timezone.now())
        return True


def _stopped_result(collector) -> dict:
    """A collector the run never started. Recorded, so the gap is visible (§13.6)."""
    return {
        "collector_key": collector.key,
        "service": collector.service,
        "auth_tier": collector.auth_tier,
        "endpoint": collector.endpoint,
        "payload": None,
        "status": ResultStatus.SKIPPED,
        "error_detail": "Not collected: the run was stopped before this collector started.",
        "duration_ms": 0,
    }


def _persist(run: CollectionRun, result: dict) -> CollectorResult:
    remediation = result.pop("remediation", "")
    if remediation:
        result["error_detail"] = f"{result.get('error_detail', '')}\nFix: {remediation}".strip()
    return CollectorResult.objects.update_or_create(
        run=run, collector_key=result.pop("collector_key"), defaults=result
    )[0]


def _record_all_skipped(run: CollectionRun, collectors, reason: str) -> None:
    CollectorResult.objects.bulk_create(
        [
            CollectorResult(
                run=run,
                collector_key=collector.key,
                service=collector.service,
                auth_tier=collector.auth_tier,
                status=ResultStatus.SKIPPED,
                error_detail=reason,
            )
            for collector in collectors
        ],
        ignore_conflicts=True,
    )


def _summarise(run: CollectionRun) -> dict:
    """Per-service counts, shown on the run detail page and in the report annex."""
    summary: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for service, status in run.results.values_list("service", "status"):
        summary[service][status] += 1
        summary[service]["total"] += 1
    return {"by_service": {k: dict(v) for k, v in summary.items()}}


def _post_process(run: CollectionRun) -> None:
    """Turn results into evidence, then flag conflicts.

    Evidence is written for every canonical control the collected data can
    answer — not just those the current assessment needs. That is what produces
    latent findings later (§2.4, §9c).
    """
    from apps.evidence.services import materialise_evidence

    from .quality import detect_conflicts

    try:
        materialise_evidence(run)
    except Exception:
        logger.exception("Evidence materialisation failed for run %s", run.pk)

    try:
        detect_conflicts(run)
    except Exception:
        logger.exception("Data quality detection failed for run %s", run.pk)

    _build_usage_run(run)

    # Evidence is in place, so the assessments this run was collected for can
    # be scored now rather than waiting for someone to find a button.
    try:
        from apps.scoring.services import score_after_collection

        score_after_collection(run)
    except Exception:
        logger.exception("Scoring after run %s failed", run.pk)


def _build_usage_run(run: CollectionRun) -> None:
    """Materialise the licence position, when usage data was collected.

    Isolated like the steps above: usage is a separate deliverable from the
    assessment, and a failure here must not cost the run its evidence.
    """
    from apps.usage.services import build_usage_run

    if not run.results.filter(collector_key__startswith="usage.").exists():
        return

    try:
        build_usage_run(run)
    except Exception:
        logger.exception("Usage run build failed for collection run %s", run.pk)


def run_health_checks(tenant, user=None) -> list:
    """Probe all three auth tiers independently. BUILD_PLAN §13.6.

    Returns ConnectionHealth rows reporting exactly which scopes and roles are
    missing, with the customer-runnable command to fix each one. A run with only
    Tier A available still produces a valid Copilot readiness assessment.
    """
    from apps.connections.models import ConnectionHealth
    from apps.core.models import AuthTier

    from .health import probe_tier

    autodiscover()
    consent = tenant.active_consent
    checks = []

    for tier in (AuthTier.A, AuthTier.B, AuthTier.C):
        for service, outcome in probe_tier(tier, tenant, consent).items():
            checks.append(
                ConnectionHealth.objects.create(
                    tenant=tenant,
                    auth_tier=tier,
                    service=service,
                    is_reachable=outcome["is_reachable"],
                    missing_scopes=outcome.get("missing_scopes", []),
                    missing_roles=outcome.get("missing_roles", []),
                    remediation=outcome.get("remediation", ""),
                    message=outcome.get("message", ""),
                    collectors_ready=outcome.get("collectors_ready", 0),
                    collectors_blocked=outcome.get("collectors_blocked", 0),
                )
            )
    return checks
