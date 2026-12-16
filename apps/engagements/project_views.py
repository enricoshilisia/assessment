"""The project workspace. One place per project, six tabs.

Replaces the old pattern where delivering one project meant visiting six global
lists and filtering each by customer. The thread connecting them was only in the
consultant's head; now it is the page.

Every view here inherits ProjectTabView, which resolves the project by its
reference (CPS-2026-0142) and supplies the tab strip. Tabs are never disabled —
see phases.py for why.

Model naming: "project" in the UI, Engagement in the database. Renaming the
model would be a large migration for no functional gain, and `reference` is
already the identifier consultants actually use.
"""

from __future__ import annotations

from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import get_object_or_404, redirect
from django.views.generic import TemplateView

from apps.evidence.models import ConsultantAssertion

from .models import Engagement
from .phases import PHASE_ORDER, build_progress


class ProjectTabView(LoginRequiredMixin, TemplateView):
    """Shared shell: header, tab strip, permissions, framework switcher."""

    #: Which tab is active. Set by each subclass.
    tab: str = ""

    def get_project(self) -> Engagement:
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(
                Engagement.objects.select_related("customer", "lead", "country"),
                reference=self.kwargs["reference"],
            )
        return self._project

    def get_assessments(self):
        return self.get_project().assessments.select_related(
            "framework", "tenant", "collection_run"
        )

    def get_active_assessment(self):
        """The assessment the framework switcher currently points at.

        Only meaningful on tabs that are per-framework (assess, report). Scope,
        connect and collect are shared: one collection run serves every
        framework on the project (§2.4), so a switcher there would imply a
        separation that does not exist.
        """
        assessments = list(self.get_assessments())
        if not assessments:
            return None
        requested = self.request.GET.get("assessment")
        if requested:
            match = next((a for a in assessments if str(a.pk) == requested), None)
            if match:
                return match
        return assessments[0]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = self.get_project()
        assessments = list(self.get_assessments())

        context.update(
            {
                "project": project,
                # Kept so templates lifted from the old pages keep working.
                "engagement": project,
                "assessments": assessments,
                "active_assessment": self.get_active_assessment(),
                # The switcher only earns its space with something to switch to.
                "show_framework_switcher": len(assessments) > 1
                and self.tab in ("assess", "report"),
                "progress": build_progress(project),
                "active_tab": self.tab,
                "can_edit": project.can_be_edited_by(self.request.user),
                "tenants": list(project.tenants),
                "nav_item": "projects",
            }
        )
        return context


# --------------------------------------------------------------------------
# Tabs
# --------------------------------------------------------------------------


class ProjectScopeView(ProjectTabView):
    """What we are assessing, for whom, and the assertions no API can answer."""

    tab = "scope"
    template_name = "projects/scope.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = self.get_project()

        assertions = {
            a.field_key: a
            for a in ConsultantAssertion.objects.filter(engagement=project).select_related(
                "stated_by"
            )
        }
        # Zipped here rather than looked up in the template: Django templates
        # cannot subscript a dict by a variable key, and the alternative is a
        # custom filter for something the view already knows.
        context["assertion_rows"] = [
            {"key": key, "label": label, "assertion": assertions.get(key)}
            for key, label in ConsultantAssertion.FIELDS
        ]
        context["assertions_answered"] = len(assertions)
        context["assertions_total"] = len(ConsultantAssertion.FIELDS)
        return context


class ProjectConnectView(ProjectTabView):
    """Tenants, consent and the pre-flight health check."""

    tab = "connect"
    template_name = "projects/connect.html"

    def get_context_data(self, **kwargs):
        from apps.connections.models import ConnectionHealth

        context = super().get_context_data(**kwargs)

        rows = []
        for tenant in context["tenants"]:
            latest: dict = {}
            for check in ConnectionHealth.objects.filter(tenant=tenant).order_by("-checked_at"):
                latest.setdefault((check.auth_tier, check.service), check)
            checks = sorted(latest.values(), key=lambda c: (c.auth_tier, c.service))
            rows.append(
                {
                    "tenant": tenant,
                    "checks": checks,
                    "failing": [c for c in checks if not c.is_reachable],
                    "last_checked": max((c.checked_at for c in checks), default=None),
                }
            )
        context["tenant_rows"] = rows
        return context


class ProjectCollectView(ProjectTabView):
    """Collection runs for this project, newest first."""

    tab = "collect"
    template_name = "projects/collect.html"

    def get_context_data(self, **kwargs):
        from apps.collectors.models import CollectionRun

        context = super().get_context_data(**kwargs)
        run_ids = [a.collection_run_id for a in context["assessments"] if a.collection_run_id]

        runs = (
            CollectionRun.objects.filter(pk__in=run_ids)
            .select_related("tenant", "triggered_by")
            .order_by("-created_at")
        )
        context["runs"] = runs
        context["latest_run"] = runs.first()
        return context


class ProjectAssessView(ProjectTabView):
    """Scores and findings for the selected framework."""

    tab = "assess"
    template_name = "projects/assess.html"

    def get_context_data(self, **kwargs):
        from apps.analytics.services import adjacent_findings
        from apps.findings.models import Finding
        from apps.findings.services import (
            pillar_summary,
            quick_wins,
            review_order,
            status_counts,
        )

        context = super().get_context_data(**kwargs)
        assessment = context["active_assessment"]

        everything = (
            Finding.objects.filter(assessment=assessment).select_related(
                "control", "control__pillar", "canonical_control"
            )
            if assessment
            else Finding.objects.none()
        )
        findings = everything

        if severity := self.request.GET.get("severity"):
            findings = findings.filter(final_severity=severity)
        if status := self.request.GET.get("status"):
            findings = findings.filter(status=status)
        if pillar := self.request.GET.get("pillar"):
            findings = findings.filter(control__pillar_id=pillar)
        findings = review_order(findings)

        context["findings"] = findings[:200]
        context["finding_total"] = findings.count()
        context["severity_filter"] = severity or ""
        context["status_filter"] = status or ""
        context["pillar_filter"] = pillar or ""
        context["by_severity"] = _severity_counts(assessment)
        if assessment:
            all_findings = list(everything)
            context["control_total"] = len(all_findings)
            context["by_status"] = status_counts(all_findings)
            context["pillar_rows"] = pillar_summary(assessment, all_findings)
            context["quick_wins"] = quick_wins(all_findings)[:8]
        # §9c: gaps outside this project's scope, marked as out of scope.
        context["adjacent"] = adjacent_findings(self.get_project().customer)
        return context


class ProjectUsageView(ProjectTabView):
    """Licence position for this project's collection."""

    tab = "usage"
    template_name = "projects/usage.html"

    def get_context_data(self, **kwargs):
        from apps.usage.models import UsageRun
        from apps.usage.services import blocked_candidates, reclaim_candidates, summarise

        context = super().get_context_data(**kwargs)
        run_ids = [a.collection_run_id for a in context["assessments"] if a.collection_run_id]

        usage_run = (
            UsageRun.objects.filter(collection_run_id__in=run_ids).order_by("-collected_at").first()
            if run_ids
            else None
        )
        context["usage_run"] = usage_run
        if usage_run:
            context["summary"] = summarise(usage_run)
            context["candidates"] = reclaim_candidates(usage_run)[:50]
            context["blocked"] = list(blocked_candidates(usage_run))[:25]
            context["skus"] = usage_run.skus.all()
        return context


class ProjectReportView(ProjectTabView):
    """Reports produced for this project."""

    tab = "report"
    template_name = "projects/report.html"

    def get_context_data(self, **kwargs):
        from apps.reporting.models import Report

        context = super().get_context_data(**kwargs)
        context["scored_count"] = sum(1 for a in context["assessments"] if a.status == "completed")
        context["reports"] = (
            Report.objects.filter(engagement=self.get_project())
            .select_related("template", "generated_by")
            .order_by("-created_at")
        )
        return context


# --------------------------------------------------------------------------
# HTMX partials
# --------------------------------------------------------------------------


class ProjectTabStripView(ProjectTabView):
    """Just the tab strip, re-rendered after an action changes phase state.

    Lets a consent or a collection start update the tabs without a full reload.
    """

    template_name = "projects/_tabs.html"

    def get(self, request, *args, **kwargs):
        self.tab = request.GET.get("tab", "")
        return super().get(request, *args, **kwargs)


class ProjectFindingsTableView(ProjectAssessView):
    """HTMX partial: the findings table, filtered."""

    template_name = "projects/_findings_table.html"


def _severity_counts(assessment) -> list[dict]:
    """Counts per severity, in descending seriousness."""
    from django.db.models import Count

    from apps.core.models import SEVERITY_ORDER, FindingStatus
    from apps.findings.models import Finding

    if assessment is None:
        return []

    # Failures only: passed, unlicensed and unassessed findings all carry
    # "informational" severity, and counting them here would bury the real work.
    counts = {
        row["final_severity"]: row["n"]
        for row in Finding.objects.filter(assessment=assessment, status=FindingStatus.FAILED)
        .values("final_severity")
        .annotate(n=Count("id"))
    }
    return [
        {"value": severity, "label": severity.title(), "count": counts.get(severity, 0)}
        for severity in reversed(SEVERITY_ORDER)
        if severity != "info"
    ]


def project_redirect(request, pk):
    """Old /engagements/<pk>/ URLs keep working.

    Bookmarks and links pasted into Teams outlive a restructure, so the old
    numeric route resolves to the new reference-based one rather than 404ing.
    """
    project = get_object_or_404(Engagement, pk=pk)
    tab = request.GET.get("tab")
    name = f"projects:{tab}" if tab in PHASE_ORDER else "projects:scope"
    return redirect(name, reference=project.reference)
