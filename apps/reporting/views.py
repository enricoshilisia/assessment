from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.generic import DetailView, ListView

from apps.audit.services import record
from apps.core.dispatch import dispatch

from .models import Report, ReportShare, ReportStatus, ShareAccessLog


class ReportListView(LoginRequiredMixin, ListView):
    model = Report
    template_name = "reporting/list.html"
    context_object_name = "reports"
    paginate_by = 50

    def get_queryset(self):
        qs = Report.objects.select_related("engagement__customer", "generated_by", "template")
        if status := self.request.GET.get("status"):
            qs = qs.filter(status=status)
        return qs


class ReportDetailView(LoginRequiredMixin, DetailView):
    model = Report
    template_name = "reporting/detail.html"
    context_object_name = "report"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["unreviewed_ai"] = self.object.unreviewed_ai_findings
        context["can_approve"] = self.object.can_be_approved and self.request.user.can(
            "approve_report"
        )
        context["shares"] = self.object.shares.all()
        context["narrative_blocks"] = self.object.narrative_blocks.all()
        return context


@login_required
def create_report(request, engagement_pk):
    """The report builder. BUILD_PLAN §9 Phase 5.

    Choosing a template and which assessments to include is an explicit step
    rather than something that happens automatically after scoring: a report is
    a deliverable, and producing one should be a decision.
    """
    from apps.collectors.tasks import workers_available
    from apps.engagements.models import AssessmentStatus, Engagement

    from .models import ReportTemplate
    from .tasks import generate_report

    engagement = get_object_or_404(Engagement, pk=engagement_pk)
    if not request.user.can("generate_report"):
        messages.error(request, "Your role cannot generate reports.")
        return redirect("engagements:detail", pk=engagement_pk)

    templates = ReportTemplate.objects.all()
    scored = engagement.assessments.filter(status=AssessmentStatus.COMPLETED)

    if request.method == "GET":
        return render(
            request,
            "reporting/create.html",
            {
                "engagement": engagement,
                "templates": templates,
                "scored": scored,
                "unscored": engagement.assessments.exclude(status=AssessmentStatus.COMPLETED),
            },
        )

    # Each of these is a distinct dead end with a distinct fix, so they are
    # reported separately rather than as one "cannot generate".
    if not templates.exists():
        messages.error(
            request,
            "No report template exists, so there is nothing to render into. "
            "Create the default with: manage.py seed_report_template",
        )
        return redirect("reporting:create", engagement_pk=engagement_pk)

    if not scored.exists():
        messages.error(
            request,
            "No assessment on this engagement has been scored, so there are no "
            "findings to report. Run collection, then score the assessment.",
        )
        return redirect("reporting:create", engagement_pk=engagement_pk)

    if workers_available() is not True:
        messages.error(
            request,
            "No worker is running, so generation would queue and never start. Start "
            "one with: celery -A config worker -P threads "
            "-Q default,collectors,sidecar,reporting",
        )
        return redirect("reporting:create", engagement_pk=engagement_pk)

    template = (
        templates.filter(pk=request.POST.get("template")).first()
        or templates.filter(is_default=True).first()
        or templates.first()
    )
    chosen = request.POST.getlist("assessments")
    included = scored.filter(pk__in=chosen) if chosen else scored

    version = engagement.reports.count() + 1
    report = Report.objects.create(
        engagement=engagement,
        template=template,
        reference=f"{engagement.reference}-R{version}",
        version=version,
        generated_by=request.user,
    )
    report.assessments.set(included)

    dispatch(generate_report, report.pk)
    record(
        actor=request.user,
        action="report.generation_started",
        target=report,
        request=request,
        metadata={"template": template.name, "assessments": included.count()},
    )
    messages.success(request, f"{report.reference} is generating.")
    return redirect("reporting:detail", pk=report.pk)


@login_required
def report_progress(request, pk):
    """HTMX polling target while a report renders.

    Generation is a queued task, so without this the page sits on "Generating"
    until someone refreshes by hand — indistinguishable from a stuck job.
    """
    from .models import ReportStatus

    report = get_object_or_404(Report, pk=pk)
    return render(
        request,
        "reporting/_progress.html",
        {
            "report": report,
            "is_generating": report.status == ReportStatus.GENERATING,
        },
    )


@require_POST
def submit_for_review(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not request.user.can("generate_report"):
        messages.error(request, "Your role cannot submit reports for review.")
        return redirect("reporting:detail", pk=pk)

    report.status = ReportStatus.IN_REVIEW
    report.save(update_fields=["status", "updated_at"])
    record(actor=request.user, action="report.submitted_for_review", target=report, request=request)
    messages.success(request, "Submitted to a Practice Lead for approval.")
    return redirect("reporting:detail", pk=pk)


@require_POST
def approve(request, pk):
    """Consultant → Practice Lead → Issued (§9 Phase 5)."""
    report = get_object_or_404(Report, pk=pk)
    if not request.user.can("approve_report"):
        messages.error(request, "Only a Practice Lead or Platform Administrator can approve.")
        return redirect("reporting:detail", pk=pk)

    # BUILD_PLAN §11: enforced by workflow state, not policy.
    unreviewed = report.unreviewed_ai_findings.count()
    if unreviewed:
        messages.error(
            request,
            f"{unreviewed} finding(s) carry AI-generated narrative that nobody has "
            f"reviewed. A report cannot be approved until every AI block is marked "
            f"reviewed.",
        )
        return redirect("reporting:detail", pk=pk)

    report.status = ReportStatus.APPROVED
    report.approved_by = request.user
    report.approved_at = timezone.now()
    report.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])
    record(actor=request.user, action="report.approved", target=report, request=request)
    messages.success(request, f"{report.reference} approved.")
    return redirect("reporting:detail", pk=pk)


@require_POST
def issue(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not request.user.can("approve_report"):
        messages.error(request, "Your role cannot issue reports.")
        return redirect("reporting:detail", pk=pk)
    if report.status != ReportStatus.APPROVED:
        messages.error(request, "Approve the report before issuing it.")
        return redirect("reporting:detail", pk=pk)

    report.issue(request.user)
    record(actor=request.user, action="report.issued", target=report, request=request)
    messages.success(request, f"{report.reference} issued. Earlier versions superseded.")
    return redirect("reporting:detail", pk=pk)


@require_POST
def mark_ai_reviewed(request, pk):
    from apps.findings.models import Finding

    report = get_object_or_404(Report, pk=pk)
    finding_id = request.POST.get("finding")
    finding = get_object_or_404(Finding, pk=finding_id)

    finding.ai_reviewed_by = request.user
    finding.ai_reviewed_at = timezone.now()
    finding.save(update_fields=["ai_reviewed_by", "ai_reviewed_at", "updated_at"])
    record(
        actor=request.user, action="finding.ai_narrative_reviewed", target=finding, request=request
    )
    return redirect("reporting:detail", pk=report.pk)


def download(request, pk, fmt):
    report = get_object_or_404(Report, pk=pk)
    if not request.user.is_authenticated:
        raise Http404
    field = report.docx_file if fmt == "docx" else report.pdf_file
    if not field:
        raise Http404(f"No {fmt.upper()} has been generated for this report.")
    record(
        actor=request.user,
        action="report.downloaded",
        target=report,
        request=request,
        metadata={"format": fmt},
    )
    return FileResponse(field.open("rb"), as_attachment=True, filename=f"{report.reference}.{fmt}")


def shared_report(request, token):
    """Public, tokenised access. BUILD_PLAN §9 Phase 10."""
    share = ReportShare.objects.filter(token=token).select_related("report").first()
    if share is None or not share.is_valid:
        return render(request, "reporting/share_invalid.html", status=404)

    ShareAccessLog.objects.create(
        share=share,
        ip_address=request.META.get("REMOTE_ADDR"),
        user_agent=request.META.get("HTTP_USER_AGENT", "")[:500],
        action="view",
    )
    return render(request, "reporting/shared.html", {"share": share, "report": share.report})
