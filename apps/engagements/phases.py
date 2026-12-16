"""Project phase state — what drives the tab strip.

A project moves through six phases: scope, connect, collect, assess, usage,
report. This module answers, for one project, where each phase stands and what
the consultant should do next.

Two deliberate properties:

- **State is information, never permission.** Every tab is always reachable.
  Consultants legitimately work out of order — re-running collection after a
  report is drafted is normal, not an error — and a UI that blocks it is wrong
  about the job rather than protective.

- **A phase is never "done" by default.** `blocked` and `attention` exist so a
  tenant with no consent or a run with unauthorised collectors reads as needing
  work rather than as quietly complete. That is the §13.6 rule applied to
  navigation: never a silent gap.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.db.models import Count

#: Ordered, and the order is the delivery sequence a consultant follows.
PHASE_ORDER = ["scope", "connect", "collect", "assess", "usage", "report"]

PHASE_LABELS = {
    "scope": "Scope",
    "connect": "Connect",
    "collect": "Collect",
    "assess": "Assess",
    "usage": "Usage",
    "report": "Report",
}


class PhaseState:
    """Visual state of one tab. Ordered by how much it needs the consultant."""

    DONE = "done"
    ACTIVE = "active"
    ATTENTION = "attention"
    BLOCKED = "blocked"
    PENDING = "pending"


@dataclass
class Phase:
    key: str
    label: str
    state: str = PhaseState.PENDING
    #: Short status shown under the tab label, e.g. "3 unauthorised".
    detail: str = ""
    #: What to do next, shown in the guidance line when this is the next step.
    next_action: str = ""
    count: int | None = None

    @property
    def is_done(self) -> bool:
        return self.state == PhaseState.DONE

    @property
    def needs_attention(self) -> bool:
        return self.state in (PhaseState.ATTENTION, PhaseState.BLOCKED)


@dataclass
class ProjectProgress:
    phases: list[Phase] = field(default_factory=list)

    def __iter__(self):
        return iter(self.phases)

    def get(self, key: str) -> Phase | None:
        return next((p for p in self.phases if p.key == key), None)

    @property
    def next_step(self) -> Phase | None:
        """The phase the consultant should look at next.

        Anything blocked or needing attention outranks simply-unstarted work: a
        failed consent is more urgent than a report not yet written, even though
        the report is later in the sequence.
        """
        for phase in self.phases:
            if phase.state == PhaseState.BLOCKED:
                return phase
        for phase in self.phases:
            if phase.state == PhaseState.ATTENTION:
                return phase
        for phase in self.phases:
            if phase.state in (PhaseState.ACTIVE, PhaseState.PENDING):
                return phase
        return None

    @property
    def completed_count(self) -> int:
        return sum(1 for p in self.phases if p.is_done)

    @property
    def percent(self) -> int:
        if not self.phases:
            return 0
        return round(self.completed_count / len(self.phases) * 100)


def build_progress(engagement) -> ProjectProgress:
    """Compute every phase's state for one project.

    One query pass, because this renders on every project page.
    """
    assessments = list(
        engagement.assessments.select_related("framework", "tenant", "collection_run")
    )
    tenants = list(engagement.tenants)

    return ProjectProgress(
        phases=[
            _scope_phase(engagement, assessments, tenants),
            _connect_phase(tenants),
            _collect_phase(assessments),
            _assess_phase(engagement, assessments),
            _usage_phase(engagement, assessments),
            _report_phase(engagement),
        ]
    )


def _scope_phase(engagement, assessments, tenants) -> Phase:
    phase = Phase(key="scope", label=PHASE_LABELS["scope"], count=len(assessments))

    if not assessments:
        phase.state = PhaseState.ACTIVE
        phase.detail = "No framework"
        phase.next_action = "Choose what to assess — add a framework and a tenant."
        return phase

    if not tenants:
        phase.state = PhaseState.BLOCKED
        phase.detail = "No tenant"
        phase.next_action = "Add a tenant to this customer, then attach it to the assessment."
        return phase

    phase.state = PhaseState.DONE
    phase.detail = f"{len(assessments)} framework{'s' if len(assessments) != 1 else ''}"
    return phase


def _connect_phase(tenants) -> Phase:
    phase = Phase(key="connect", label=PHASE_LABELS["connect"], count=len(tenants))

    if not tenants:
        phase.state = PhaseState.PENDING
        phase.detail = "No tenant"
        phase.next_action = "Add a tenant before requesting consent."
        return phase

    connected = [t for t in tenants if t.is_connected]
    if not connected:
        phase.state = PhaseState.BLOCKED
        phase.detail = "No consent"
        phase.next_action = (
            "Send a consent link and have a Global Administrator accept it. "
            "Two manual role assignments follow (§13.5)."
        )
        return phase

    if len(connected) < len(tenants):
        phase.state = PhaseState.ATTENTION
        phase.detail = f"{len(connected)}/{len(tenants)} connected"
        phase.next_action = "Some tenants have no active consent and will not be collected."
        return phase

    phase.state = PhaseState.DONE
    phase.detail = f"{len(connected)} connected"
    return phase


def _collect_phase(assessments) -> Phase:
    from apps.collectors.models import ResultStatus

    runs = [a.collection_run for a in assessments if a.collection_run_id]
    phase = Phase(key="collect", label=PHASE_LABELS["collect"])

    if not runs:
        phase.state = PhaseState.PENDING
        phase.detail = "Not run"
        phase.next_action = "Run a collection to read the customer's environment."
        return phase

    run = max(runs, key=lambda r: r.created_at)

    if run.status in ("queued", "running", "paused"):
        phase.state = PhaseState.ACTIVE
        phase.detail = "Running"
        phase.next_action = "Collection is in progress."
        return phase

    counts = {
        row["status"]: row["n"] for row in run.results.values("status").annotate(n=Count("id"))
    }
    total = sum(counts.values())
    failed = sum(
        n
        for status, n in counts.items()
        if status in (ResultStatus.UNAUTHORISED, ResultStatus.ERROR, ResultStatus.THROTTLED)
    )
    phase.count = total

    if run.status == "failed":
        phase.state = PhaseState.BLOCKED
        phase.detail = "Failed"
        phase.next_action = "The collection run failed. Check connection health and retry."
        return phase

    if failed:
        # Not an error: a gap that must be visible and stated in the report.
        phase.state = PhaseState.ATTENTION
        phase.detail = f"{failed} not collected"
        phase.next_action = (
            f"{failed} collectors could not run. Review the coverage gaps — the "
            f"report must state which sections were not assessed."
        )
        return phase

    phase.state = PhaseState.DONE
    phase.detail = f"{total} collectors"
    return phase


def _assess_phase(engagement, assessments) -> Phase:
    from apps.engagements.models import AssessmentStatus
    from apps.findings.models import Finding

    phase = Phase(key="assess", label=PHASE_LABELS["assess"])

    if not assessments:
        phase.state = PhaseState.PENDING
        phase.detail = "No framework"
        return phase

    scored = [a for a in assessments if a.status == AssessmentStatus.COMPLETED]
    if not scored:
        phase.state = PhaseState.PENDING
        phase.detail = "Not scored"
        phase.next_action = "Score the assessment once collection has finished."
        return phase

    findings = Finding.objects.filter(assessment__engagement=engagement)
    critical = findings.filter(final_severity="critical").count()
    total = findings.count()
    phase.count = total

    if critical:
        phase.state = PhaseState.ATTENTION
        phase.detail = f"{critical} critical"
        phase.next_action = f"{critical} critical findings need review before the report."
        return phase

    phase.state = PhaseState.DONE
    phase.detail = f"{total} finding{'s' if total != 1 else ''}"
    return phase


def _usage_phase(engagement, assessments) -> Phase:
    """Usage is optional: a project may never collect licence data at all.

    So it is PENDING rather than BLOCKED when absent — an unstarted optional
    step must not read as something gone wrong.
    """
    from apps.usage.models import UsageRun

    phase = Phase(key="usage", label=PHASE_LABELS["usage"])

    run_ids = [a.collection_run_id for a in assessments if a.collection_run_id]
    usage_run = (
        UsageRun.objects.filter(collection_run_id__in=run_ids).order_by("-collected_at").first()
        if run_ids
        else None
    )

    if usage_run is None:
        phase.state = PhaseState.PENDING
        phase.detail = "Not collected"
        phase.next_action = (
            "Licence data was not collected. Grant Reports.Read.All and re-run "
            "collection to produce a licence position."
        )
        return phase

    phase.count = usage_run.reclaimable_seats

    if usage_run.names_concealed:
        phase.state = PhaseState.ATTENTION
        phase.detail = "Names concealed"
        phase.next_action = (
            "This tenant conceals user names in usage reports, so per-user rows "
            "cannot be attributed. Clear the setting and re-run."
        )
        return phase

    phase.state = PhaseState.DONE
    phase.detail = (
        f"{usage_run.reclaimable_seats} reclaimable"
        if usage_run.reclaimable_seats
        else "No waste found"
    )
    return phase


def _report_phase(engagement) -> Phase:
    from apps.reporting.models import Report

    phase = Phase(key="report", label=PHASE_LABELS["report"])
    reports = list(Report.objects.filter(engagement=engagement).order_by("-created_at"))
    phase.count = len(reports)

    if not reports:
        phase.state = PhaseState.PENDING
        phase.detail = "Not started"
        phase.next_action = "Generate the report once findings have been reviewed."
        return phase

    latest = reports[0]
    if latest.status in ("issued", "approved"):
        phase.state = PhaseState.DONE
        phase.detail = latest.get_status_display()
        return phase

    phase.state = PhaseState.ACTIVE
    phase.detail = latest.get_status_display()
    phase.next_action = f"Report {latest.reference} is {latest.get_status_display().lower()}."
    return phase
