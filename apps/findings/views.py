from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST
from django.views.generic import ListView

from apps.audit.services import record
from apps.core.models import FindingStatus, Severity
from apps.engagements.models import Assessment

from .models import Finding, LatentFinding, ScoreOverride
from .services import STATUS_ORDER, review_order


class FindingListView(LoginRequiredMixin, ListView):
    """Findings review screen — filter by pillar, severity, provenance (§9 Phase 4)."""

    model = Finding
    template_name = "findings/list.html"
    context_object_name = "findings"
    paginate_by = 100

    def get_queryset(self):
        qs = Finding.objects.select_related(
            "control__pillar", "canonical_control", "assessment__engagement__customer"
        )
        if assessment_id := self.request.GET.get("assessment"):
            qs = qs.filter(assessment_id=assessment_id)
        if severity := self.request.GET.get("severity"):
            qs = qs.filter(final_severity=severity)
        if status := self.request.GET.get("status"):
            qs = qs.filter(status=status)
        if provenance := self.request.GET.get("provenance"):
            qs = qs.filter(provenance=provenance)
        if pillar := self.request.GET.get("pillar"):
            qs = qs.filter(control__pillar_id=pillar)
        if self.request.GET.get("open_only"):
            qs = qs.filter(is_resolved=False)
        return review_order(qs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["severities"] = Severity.choices
        context["statuses"] = [(s, FindingStatus(s).label.split(" — ")[0]) for s in STATUS_ORDER]
        context["filters"] = self.request.GET
        assessment_id = self.request.GET.get("assessment")
        if assessment_id:
            context["assessment"] = Assessment.objects.filter(pk=assessment_id).first()
        return context


@require_POST
def override_score(request, pk):
    """BUILD_PLAN §2.6 — every automated score can be overridden, with a reason.

    Reports show the adjusted score; the audit trail retains the machine original.
    """
    finding = get_object_or_404(Finding, pk=pk)
    if not request.user.can("override_score"):
        messages.error(request, "Your role cannot override scores.")
        return redirect("findings:list")

    reason = (request.POST.get("reason") or "").strip()
    if not reason:
        messages.error(request, "An override requires a reason. This is not optional.")
        return redirect(f"{request.META.get('HTTP_REFERER', '/')}")

    new_severity = request.POST.get("severity") or finding.final_severity
    try:
        new_score = float(request.POST.get("score") or finding.final_score or 0)
    except ValueError:
        messages.error(request, "Score must be a number.")
        return redirect(f"{request.META.get('HTTP_REFERER', '/')}")

    override = ScoreOverride.objects.create(
        finding=finding,
        old_score=finding.final_score,
        new_score=new_score,
        old_severity=finding.final_severity,
        new_severity=new_severity,
        reason=reason,
        overridden_by=request.user,
    )
    # machine_score is deliberately untouched — it is the record of what the
    # collectors actually said.
    finding.final_score = new_score
    finding.final_severity = new_severity
    # An override is the consultant's judgement, so it settles an investigate
    # finding into pass or fail. Unassessed and unlicensed stay as they are:
    # a score cannot conjure the evidence or the capability.
    if finding.status in (FindingStatus.INVESTIGATE, FindingStatus.PASSED, FindingStatus.FAILED):
        finding.status = (
            FindingStatus.PASSED if new_severity == Severity.INFO else FindingStatus.FAILED
        )
    finding.save(update_fields=["final_score", "final_severity", "status", "updated_at"])

    record(
        actor=request.user,
        action="finding.score_overridden",
        target=finding,
        request=request,
        metadata={"reason": reason, "from": override.old_severity, "to": new_severity},
    )
    messages.success(request, f"{finding.control.code} overridden.")
    return redirect(f"{request.META.get('HTTP_REFERER', '/')}")


class LatentFindingListView(LoginRequiredMixin, ListView):
    """Gaps outside every assessed scope. Never included in a report (§9c)."""

    model = LatentFinding
    template_name = "findings/latent_list.html"
    context_object_name = "latent_findings"
    paginate_by = 100

    def get_queryset(self):
        qs = LatentFinding.objects.filter(
            dismissed_by__isnull=True, promoted_to__isnull=True
        ).select_related("tenant__customer", "canonical_control__domain")
        if customer := self.request.GET.get("customer"):
            qs = qs.filter(tenant__customer__slug=customer)
        return qs


@require_POST
def dismiss_latent(request, pk):
    """Dismissal with reason, so noise clears permanently (§9c)."""
    latent = get_object_or_404(LatentFinding, pk=pk)
    if not request.user.can("dismiss_latent_finding"):
        messages.error(request, "Your role cannot dismiss latent findings.")
        return redirect("findings:latent_list")

    reason = (request.POST.get("reason") or "").strip()
    if not reason:
        messages.error(request, "Dismissal requires a reason.")
        return redirect("findings:latent_list")

    latent.dismissed_by = request.user
    latent.dismissal_reason = reason
    latent.save(update_fields=["dismissed_by", "dismissal_reason", "updated_at"])
    record(
        actor=request.user,
        action="latent_finding.dismissed",
        target=latent,
        request=request,
        metadata={"reason": reason},
    )
    messages.success(request, "Dismissed. It will not resurface.")
    return redirect("findings:latent_list")
