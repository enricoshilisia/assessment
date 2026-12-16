from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count
from django.views.generic import ListView, TemplateView

from apps.catalog.models import Control

from .models import CanonicalControl, CanonicalDomain


class CanonicalControlListView(LoginRequiredMixin, ListView):
    model = CanonicalControl
    template_name = "taxonomy/list.html"
    context_object_name = "controls"
    paginate_by = 100

    def get_queryset(self):
        qs = (
            CanonicalControl.objects.select_related("domain")
            .annotate(
                mapping_count=Count("mappings", distinct=True),
                finding_count=Count("findings", distinct=True),
            )
            # Explicit ordering: annotate() can drop Meta.ordering, and paginating
            # an unordered queryset yields inconsistent pages.
            .order_by("domain__order", "code")
        )
        if domain := self.request.GET.get("domain"):
            qs = qs.filter(domain__code=domain)
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["domains"] = CanonicalDomain.objects.annotate(n=Count("controls"))
        return context


class CoverageReportView(LoginRequiredMixin, TemplateView):
    """Unmapped-control coverage report (§9 Phase 1).

    A framework control with no canonical mapping is invisible to the portfolio
    dashboard, so this is the check that the taxonomy is actually doing its job.
    """

    template_name = "taxonomy/coverage.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["unmapped_controls"] = (
            Control.objects.filter(canonical_mappings__isnull=True)
            .select_related("pillar__framework")
            .order_by("pillar__framework__name", "pillar__order", "order")
        )
        context["unused_canonicals"] = CanonicalControl.objects.filter(
            mappings__isnull=True
        ).select_related("domain")
        context["assertion_only"] = CanonicalControl.objects.filter(is_api_observable=False)
        return context
