"""Controlling collection runs: pause, resume, stop, delete.

The runner honours pause and stop between collectors (runner.checkpoint), so
these functions only record what was asked. The one exception is an orphaned
run — live on paper, but its process has gone — which nothing will ever
finalise, so stopping it finalises it here.
"""

from __future__ import annotations

from django.utils import timezone

from .models import CollectionRun, ResultStatus, RunControl, RunStatus


class RunControlError(Exception):
    """The requested action does not apply to the run in its current state."""


def live_run_for(tenant) -> CollectionRun | None:
    """The run currently working this tenant, ignoring ones whose process died."""
    for run in CollectionRun.objects.filter(
        tenant=tenant, status__in=[RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.PAUSED]
    ):
        if not run.is_orphaned:
            return run
    return None


def pause(run: CollectionRun) -> None:
    if not run.is_live:
        raise RunControlError("Only a running collection can be paused.")
    if run.control == RunControl.STOP:
        raise RunControlError("This run is already stopping.")
    run.control = RunControl.PAUSE
    run.save(update_fields=["control", "updated_at"])


def resume(run: CollectionRun) -> None:
    if run.control != RunControl.PAUSE:
        raise RunControlError("This run is not paused.")
    run.control = RunControl.NONE
    run.save(update_fields=["control", "updated_at"])


def stop(run: CollectionRun) -> bool:
    """Ask a live run to stop. Returns True when it was finalised immediately."""
    if not run.is_live:
        raise RunControlError("This run has already finished.")
    orphaned = run.is_orphaned
    run.control = RunControl.STOP
    run.save(update_fields=["control", "updated_at"])
    if orphaned:
        _finalise_orphan(run)
        return True
    return False


def _finalise_orphan(run: CollectionRun) -> None:
    """Close a run nothing is executing, recording what it never reached."""
    from .runner import collectors_in_scope

    reached = set(run.results.values_list("collector_key", flat=True))
    for collector in collectors_in_scope(run.scope):
        if collector.key in reached:
            continue
        run.results.create(
            collector_key=collector.key,
            service=collector.service,
            auth_tier=collector.auth_tier,
            endpoint=collector.endpoint,
            status=ResultStatus.SKIPPED,
            error_detail=(
                "Not collected: the run stopped responding (its process ended) and was "
                "stopped before this collector ran."
            ),
            duration_ms=0,
        )
    run.finalise()
    run.summary = {**run.summary, "orphaned": True, "stopped_at": timezone.now().isoformat()}
    run.save(update_fields=["summary", "updated_at"])


def delete(run: CollectionRun) -> None:
    """Remove a finished run nothing depends on.

    A run that assessments were scored from is evidence behind a report, so it
    is refused rather than deleted (rule 1: every finding traces to an API
    response). A live run must be stopped first.
    """
    if run.is_live:
        raise RunControlError("Stop the run before deleting it.")
    if run.assessments.exists():
        raise RunControlError(
            "Assessments are linked to this run, so it is evidence behind their findings "
            "and cannot be deleted."
        )
    from apps.evidence.models import Evidence

    # Scoring reads current evidence through its collector result. Deleting the
    # run behind current evidence would quietly empty the next scoring.
    if Evidence.objects.filter(collector_result__run=run, is_current=True).exists():
        raise RunControlError(
            "This run holds the tenant's current evidence. Run a newer collection first; "
            "this one can be deleted once it has been superseded."
        )
    run.delete()
