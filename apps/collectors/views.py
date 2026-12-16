import logging
from collections import defaultdict
from io import BytesIO

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from django.views.generic import DetailView, ListView

from apps.audit.services import record
from apps.core.dispatch import dispatch

from .models import CollectionRun, ResultStatus, RunStatus
from .registry import all_collectors

logger = logging.getLogger(__name__)


class RunListView(LoginRequiredMixin, ListView):
    model = CollectionRun
    template_name = "collectors/run_list.html"
    context_object_name = "runs"
    paginate_by = 50

    def get_queryset(self):
        return CollectionRun.objects.select_related("tenant__customer", "triggered_by")


class RunDetailView(LoginRequiredMixin, DetailView):
    model = CollectionRun
    template_name = "collectors/run_detail.html"
    context_object_name = "run"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Errors are surfaced, not swallowed (§9 Phase 2).
        results = list(self.object.results.order_by("service", "collector_key"))
        context["results"] = results
        context["quality_flags"] = self.object.quality_flags.all()
        context["lz_pattern"] = self.object.lz_patterns.first()

        # Which services actually returned data, so a re-run can skip the rest
        # rather than spending minutes re-proving what is already known broken.
        by_service = defaultdict(lambda: {"ok": 0, "failed": 0})
        for result in results:
            bucket = "ok" if result.status == ResultStatus.OK else "failed"
            by_service[result.service][bucket] += 1
        context["service_health"] = dict(by_service)
        context["healthy_services"] = sorted(
            s for s, counts in by_service.items() if counts["ok"] > 0
        )
        # The progress panel is included on first render as well as polled.
        # Without its context the panel rendered blank, showed a finished tick
        # and never began polling, so a live run looked frozen.
        context.update(progress_context(self.object))
        context["has_failures"] = any(r.status != ResultStatus.OK for r in results)
        return context


def progress_context(run) -> dict:
    """Everything the live progress panel renders.

    Grouped by service because that is how the runner actually executes —
    concurrently within a service, sequentially across services — so a panel
    grouped this way shows where the run genuinely is, rather than a single bar
    creeping along while one slow service holds everything up.
    """
    results = list(run.results.order_by("service", "collector_key"))
    by_key = {r.collector_key: r for r in results}

    expected = []
    try:
        from .runner import collectors_in_scope

        expected = collectors_in_scope(run.scope)
    except Exception:  # a broken registry must not blank the progress page
        logger.exception("Could not resolve expected collectors for run %s", run.pk)

    services: dict[str, dict] = {}
    for collector in expected:
        bucket = services.setdefault(
            collector.service,
            {
                "service": collector.service,
                "rows": [],
                "done": 0,
                "ok": 0,
                "failed": 0,
                "total": 0,
                "auth_tier": collector.auth_tier,
            },
        )
        bucket["total"] += 1
        result = by_key.get(collector.key)
        bucket["rows"].append(
            {
                "key": collector.key,
                "display_name": collector.display_name,
                "auth_tier": collector.auth_tier,
                "result": result,
                # Pending rows are shown greyed rather than omitted, so the panel
                # does not appear to shrink and regrow as results arrive.
                "state": result.status if result else "pending",
            }
        )
        if result is not None:
            bucket["done"] += 1
            if result.status == ResultStatus.OK:
                bucket["ok"] += 1
            else:
                bucket["failed"] += 1

    # Any result whose collector is no longer registered still deserves a row.
    for result in results:
        if not any(
            result.collector_key == row["key"]
            for bucket in services.values()
            for row in bucket["rows"]
        ):
            bucket = services.setdefault(
                result.service,
                {
                    "service": result.service,
                    "rows": [],
                    "done": 0,
                    "ok": 0,
                    "failed": 0,
                    "total": 0,
                    "auth_tier": result.auth_tier,
                },
            )
            bucket["total"] += 1
            bucket["done"] += 1
            bucket["ok"] += result.status == ResultStatus.OK
            bucket["failed"] += result.status != ResultStatus.OK
            bucket["rows"].append(
                {
                    "key": result.collector_key,
                    "display_name": result.collector_key,
                    "auth_tier": result.auth_tier,
                    "result": result,
                    "state": result.status,
                }
            )

    for bucket in services.values():
        bucket["percent"] = int(bucket["done"] / bucket["total"] * 100) if bucket["total"] else 0
        bucket["is_running"] = 0 < bucket["done"] < bucket["total"]
        bucket["is_complete"] = bucket["done"] >= bucket["total"] and bucket["total"] > 0

    done = sum(b["done"] for b in services.values())
    total = sum(b["total"] for b in services.values())
    ok = sum(b["ok"] for b in services.values())
    failed = sum(b["failed"] for b in services.values())

    elapsed = run.duration_seconds or 0
    remaining = None
    if done and total > done and elapsed:
        # Linear estimate. Honest enough to set expectations, and labelled as an
        # estimate rather than presented as a countdown.
        remaining = int((elapsed / done) * (total - done))

    return {
        "run": run,
        "services": sorted(services.values(), key=lambda b: b["service"]),
        "done": done,
        "total": total,
        "ok": ok,
        "failed": failed,
        "percent": int(done / total * 100) if total else 0,
        "elapsed": int(elapsed),
        "remaining": remaining,
        "is_live": run.is_live,
        "is_paused": run.status == RunStatus.PAUSED or run.control == "pause",
        "is_stopping": run.control == "stop" and run.is_live,
        "is_orphaned": run.is_orphaned,
    }


def run_progress(request, pk):
    """HTMX polling target for the live progress panel (§9 Phase 2)."""
    run = get_object_or_404(CollectionRun, pk=pk)
    return render(request, "collectors/_progress.html", progress_context(run))


class RunDataView(LoginRequiredMixin, DetailView):
    """What the collected evidence says, on screen.

    Observations, not a data dump — the full detail is the Excel export. And
    not scoring either: that belongs to a versioned framework with weights, a
    jurisdiction overlay and human review.
    """

    model = CollectionRun
    template_name = "collectors/run_data.html"
    context_object_name = "run"

    def get_context_data(self, **kwargs):
        from .analysis import analyse_run

        context = super().get_context_data(**kwargs)
        context["analysis"] = analyse_run(self.object)
        # Named explicitly so the page can say which sections are absent,
        # rather than letting a gap read as a clean result.
        context["unavailable"] = self.object.results.exclude(status=ResultStatus.OK).order_by(
            "collector_key"
        )
        return context


def export_run_xlsx(request, pk):
    """Interim Excel export of everything a run collected."""
    from apps.reporting.exports import build_run_workbook, run_workbook_filename

    run = get_object_or_404(
        CollectionRun.objects.select_related("tenant__customer", "triggered_by"), pk=pk
    )
    if not request.user.is_authenticated:
        return redirect("accounts:login")

    workbook = build_run_workbook(run)
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)

    record(
        actor=request.user,
        action="collection.exported",
        target=run,
        request=request,
        metadata={"format": "xlsx", "customer": run.tenant.customer.name},
    )

    response = HttpResponse(
        buffer.read(),
        content_type=("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    )
    response["Content-Disposition"] = f'attachment; filename="{run_workbook_filename(run)}"'
    return response


@require_POST
def rerun_scoped(request, pk):
    """Re-run a collection, limited to the services that actually worked.

    After a partial run the blocked collectors are known. Re-running everything
    spends minutes re-proving that Purview still lacks a certificate; scoping to
    what returned data turns a five-minute wait into seconds.
    """
    from .tasks import execute_collection_run

    previous = get_object_or_404(CollectionRun, pk=pk)
    if not request.user.can("run_collection"):
        messages.error(request, "Your role cannot run collection.")
        return redirect("collectors:run_detail", pk=pk)

    tenant = previous.tenant
    if not tenant.is_connected:
        messages.error(request, "This tenant has no active consent.")
        return redirect("collectors:run_detail", pk=pk)
    from .services import live_run_for

    if live := live_run_for(tenant):
        messages.error(
            request, f"Run {live.pk} is still collecting from this tenant. Stop it first."
        )
        return redirect("collectors:run_detail", pk=live.pk)

    requested = request.POST.getlist("services")
    if not requested:
        requested = sorted(
            previous.results.filter(status=ResultStatus.OK)
            .values_list("service", flat=True)
            .distinct()
        )
    if not requested:
        messages.error(
            request,
            "No service returned data last time, so there is nothing to narrow to. "
            "Fix the connection and run a full collection.",
        )
        return redirect("collectors:run_detail", pk=pk)

    run = CollectionRun.objects.create(
        tenant=tenant,
        consent=tenant.active_consent,
        triggered_by=request.user,
        scope={"services": requested},
    )
    dispatch(execute_collection_run, run.pk)
    record(
        actor=request.user,
        action="collection.started",
        target=run,
        request=request,
        metadata={"scope": requested, "rerun_of": previous.pk},
    )
    messages.success(request, f"Collection started, scoped to: {', '.join(requested)}.")
    return redirect("collectors:run_detail", pk=run.pk)


class CollectorCatalogueView(LoginRequiredMixin, ListView):
    """Every registered collector, what it reads and what it answers.

    Useful when authoring a framework: a control's collector_key must name one
    of these, and its payload keys are what scoring rules read.
    """

    template_name = "collectors/catalogue.html"
    context_object_name = "collectors"

    def get_queryset(self):
        return sorted(all_collectors(), key=lambda c: (c.service, c.key))


@require_POST
def run_control(request, pk, action):
    """Pause, resume or stop a live run. Honoured between collectors."""
    from . import services

    run = get_object_or_404(CollectionRun, pk=pk)
    if not request.user.can("run_collection"):
        messages.error(request, "Your role cannot control collection runs.")
        return redirect("collectors:run_detail", pk=pk)

    handlers = {"pause": services.pause, "resume": services.resume, "stop": services.stop}
    if action not in handlers:
        raise Http404
    try:
        finalised = handlers[action](run)
    except services.RunControlError as exc:
        messages.error(request, str(exc))
    else:
        record(actor=request.user, action=f"collection.{action}", target=run, request=request)
        if action == "stop":
            messages.success(
                request,
                "Run stopped. Its process had ended, so it was closed now."
                if finalised
                else "Stopping: collectors already running will finish; nothing new starts.",
            )

    run.refresh_from_db()
    if request.headers.get("HX-Request"):
        return render(request, "collectors/_progress.html", progress_context(run))
    return redirect("collectors:run_detail", pk=pk)


@require_POST
def run_delete(request, pk):
    from . import services

    run = get_object_or_404(CollectionRun, pk=pk)
    if not request.user.can("run_collection"):
        messages.error(request, "Your role cannot delete collection runs.")
        return redirect("collectors:run_detail", pk=pk)
    label = str(run)
    try:
        services.delete(run)
    except services.RunControlError as exc:
        messages.error(request, str(exc))
        return redirect("collectors:run_detail", pk=pk)
    record(
        actor=request.user,
        action="collection.deleted",
        target=None,
        request=request,
        metadata={"run": label, "run_id": pk},
    )
    messages.success(request, f"Deleted {label}.")
    return redirect("collectors:run_list")
