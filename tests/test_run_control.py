"""Pausing, resuming, stopping and deleting collection runs.

Stop and pause are requests honoured between collectors. What matters most is
that a stopped run never reads as complete: every collector it did not reach is
recorded as skipped, so the report still says what was not assessed.
"""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.collectors import runner, services
from apps.collectors.models import (
    CollectionRun,
    CollectorResult,
    ResultStatus,
    RunControl,
    RunStatus,
)


@pytest.fixture
def run(db, tenant, admin_user):
    return CollectionRun.objects.create(
        tenant=tenant, triggered_by=admin_user, status=RunStatus.RUNNING
    )


def _age(run, minutes):
    CollectionRun.objects.filter(pk=run.pk).update(
        updated_at=timezone.now() - timedelta(minutes=minutes)
    )
    run.refresh_from_db()


# --------------------------------------------------------------------------
# The runner's checkpoint
# --------------------------------------------------------------------------


def test_checkpoint_lets_a_normal_run_proceed_and_heartbeats(run):
    _age(run, 30)
    assert runner.checkpoint(run.pk) is True
    run.refresh_from_db()
    assert not run.is_orphaned


def test_checkpoint_refuses_once_stop_is_requested(run):
    services.stop(run)
    assert runner.checkpoint(run.pk) is False


def test_paused_run_waits_then_continues_on_resume(run, monkeypatch):
    services.pause(run)
    seen = []

    def sleep(seconds):
        # The runner is waiting: the run must show Paused and must not have
        # been allowed to start a collector. Resume it, as a person would.
        run.refresh_from_db()
        seen.append(run.status)
        services.resume(run)

    monkeypatch.setattr(runner.time, "sleep", sleep)
    assert runner.checkpoint(run.pk) is True
    assert seen == [RunStatus.PAUSED]
    run.refresh_from_db()
    assert run.status == RunStatus.RUNNING


# Committed transactions: collectors run on worker threads with their own
# database connections, which cannot see a test's uncommitted stop request.
@pytest.mark.django_db(transaction=True)
def test_a_stopped_run_records_unreached_collectors_and_ends_stopped(run, monkeypatch):
    calls = []

    class Collector:
        def __init__(self, key):
            self.key, self.service, self.auth_tier, self.endpoint = key, "graph", "a", "/x"

        def run(self, consent, tenant):
            calls.append(self.key)
            return {
                "collector_key": self.key,
                "service": "graph",
                "auth_tier": "a",
                "endpoint": "/x",
                "payload": {},
                "status": ResultStatus.OK,
                "error_detail": "",
                "duration_ms": 1,
            }

    services.stop(run)
    runner._run_service(run, None, run.tenant, [Collector("one"), Collector("two")])
    run.finalise()

    assert calls == []
    assert set(run.results.values_list("status", flat=True)) == {ResultStatus.SKIPPED}
    assert run.status == RunStatus.STOPPED


# --------------------------------------------------------------------------
# Services
# --------------------------------------------------------------------------


def test_stopping_an_orphaned_run_closes_it_at_once(run):
    _age(run, 30)
    assert services.stop(run) is True
    run.refresh_from_db()
    assert run.status == RunStatus.STOPPED
    assert run.summary["orphaned"] is True
    skipped = run.results.filter(status=ResultStatus.SKIPPED)
    assert skipped.exists()
    assert "stopped responding" in skipped.first().error_detail


def test_a_live_run_cannot_be_deleted(run):
    with pytest.raises(services.RunControlError):
        services.delete(run)


def test_a_run_holding_current_evidence_cannot_be_deleted(run, canonical_control):
    from apps.evidence.models import Evidence

    run.status = RunStatus.COMPLETE
    run.save()
    result = CollectorResult.objects.create(
        run=run, collector_key="entra.mfa_coverage", service="graph", status=ResultStatus.OK
    )
    Evidence.objects.create(
        tenant=run.tenant,
        canonical_control=canonical_control,
        source="collector",
        collector_result=result,
        payload={},
        collected_at=timezone.now(),
        is_current=True,
    )
    with pytest.raises(services.RunControlError, match="current evidence"):
        services.delete(run)


def test_an_unused_finished_run_can_be_deleted(run):
    run.status = RunStatus.FAILED
    run.save()
    services.delete(run)
    assert not CollectionRun.objects.filter(pk=run.pk).exists()


def test_live_run_for_ignores_runs_whose_process_died(run):
    assert services.live_run_for(run.tenant) == run
    _age(run, 30)
    assert services.live_run_for(run.tenant) is None


# --------------------------------------------------------------------------
# Screens
# --------------------------------------------------------------------------


@pytest.fixture
def signed_in(client, admin_user):
    client.force_login(admin_user)
    return client


def test_pause_button_over_htmx_returns_the_panel_with_resume(signed_in, run):
    response = signed_in.post(
        reverse("collectors:run_control", args=[run.pk, "pause"]), HTTP_HX_REQUEST="true"
    )
    assert response.status_code == 200
    body = response.content.decode()
    assert "Resume" in body and "Pausing" in body
    run.refresh_from_db()
    assert run.control == RunControl.PAUSE


def test_live_panel_offers_pause_and_stop(signed_in, run):
    body = signed_in.get(reverse("collectors:run_detail", args=[run.pk])).content.decode()
    assert "Pause" in body and "Stop" in body
    assert "Delete run" not in body


def test_unknown_action_is_not_found(signed_in, run):
    response = signed_in.post(reverse("collectors:run_control", args=[run.pk, "explode"]))
    assert response.status_code == 404


def test_a_second_run_is_not_started_while_one_is_live(signed_in, run, monkeypatch):
    previous = CollectionRun.objects.create(
        tenant=run.tenant, triggered_by=run.triggered_by, status=RunStatus.COMPLETE
    )
    monkeypatch.setattr(type(run.tenant), "is_connected", property(lambda self: True))
    before = CollectionRun.objects.count()
    response = signed_in.post(reverse("collectors:rerun_scoped", args=[previous.pk]))
    assert CollectionRun.objects.count() == before
    assert response.url == reverse("collectors:run_detail", args=[run.pk])
