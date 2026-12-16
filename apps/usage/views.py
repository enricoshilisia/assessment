"""Consultant-facing usage views. Thin — logic is in services.py."""

from __future__ import annotations

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.views.generic import DetailView, ListView

from .exports import build_usage_workbook
from .models import ReclaimCategory, UsageRun
from .services import blocked_candidates, reclaim_candidates, summarise


class UsageRunListView(LoginRequiredMixin, ListView):
    template_name = "usage/run_list.html"
    context_object_name = "runs"
    paginate_by = 50

    def get_queryset(self):
        return UsageRun.objects.select_related("tenant", "tenant__customer").order_by(
            "-collected_at"
        )


class UsageRunDetailView(LoginRequiredMixin, DetailView):
    model = UsageRun
    template_name = "usage/run_detail.html"
    context_object_name = "run"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        run = self.object

        context["summary"] = summarise(run)
        context["candidates"] = reclaim_candidates(run)[:100]
        context["blocked"] = blocked_candidates(run)[:50]
        context["skus"] = run.skus.all()
        return context


class UserUsageTableView(LoginRequiredMixin, DetailView):
    """HTMX partial: the filterable per-user table."""

    model = UsageRun
    template_name = "usage/_user_table.html"
    context_object_name = "run"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        users = self.object.users.all()

        query = (self.request.GET.get("q") or "").strip()
        if query:
            users = users.filter(upn__icontains=query)

        category = self.request.GET.get("category")
        if category in ReclaimCategory.values:
            users = users.filter(reclaim_category=category)

        if self.request.GET.get("licensed") == "1":
            users = users.filter(licence_count__gt=0)

        context["users"] = users[:500]
        context["categories"] = ReclaimCategory.choices
        context["filters"] = {"q": query, "category": category or ""}
        return context


class UsageWorkbookView(LoginRequiredMixin, DetailView):
    model = UsageRun

    def get(self, request, *args, **kwargs):
        run = self.get_object()
        workbook = build_usage_workbook(run)

        filename = (
            f"{run.tenant.customer.slug}-usage-{run.collected_at:%Y%m%d}.xlsx"
            if hasattr(run.tenant, "customer")
            else f"usage-{run.pk}.xlsx"
        )
        response = HttpResponse(
            workbook,
            content_type=(
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ),
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response


class UsageReportView(LoginRequiredMixin, DetailView):
    """Word/PDF renewal report."""

    model = UsageRun

    def get(self, request, *args, **kwargs):
        from .reporting import build_usage_document

        run = get_object_or_404(UsageRun, pk=self.kwargs["pk"])
        document, filename, content_type = build_usage_document(
            run, as_pdf=request.GET.get("format") == "pdf"
        )
        response = HttpResponse(document, content_type=content_type)
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response
