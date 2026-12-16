from datetime import timedelta

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.utils import timezone
from django.views.generic import ListView

from .models import Country, JurisdictionRequirement, Regulation


class RegulationListView(LoginRequiredMixin, ListView):
    model = Regulation
    template_name = "jurisdictions/list.html"
    context_object_name = "regulations"

    def get_queryset(self):
        qs = Regulation.objects.select_related("country", "verified_by", "superseded_by")
        if country := self.request.GET.get("country"):
            qs = qs.filter(country__iso2=country)
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        cutoff = timezone.now().date() - timedelta(days=settings.REGULATION_STALE_DAYS)
        # The §15 staleness report. A sovereignty report citing a repealed
        # provision destroys credibility with exactly the buyers this targets.
        context["stale"] = Regulation.objects.filter(superseded_by__isnull=True).filter(
            last_verified__lt=cutoff
        ) | Regulation.objects.filter(superseded_by__isnull=True, last_verified__isnull=True)
        context["stale_days"] = settings.REGULATION_STALE_DAYS
        context["countries"] = Country.objects.filter(is_supported=True)
        context["requirement_rows"] = _requirement_summary()
        return context


def _requirement_summary() -> list[dict]:
    """Per country: how many obligations are verified and how many await review.

    Only verified rows change a finding, so this is the honest measure of how
    far each country's legal content actually reaches into a report.
    """
    from django.db.models import Count, Q

    return list(
        JurisdictionRequirement.objects.values("country__iso2", "country__name")
        .annotate(
            verified=Count("id", filter=Q(is_proposed=False)),
            mandatory=Count("id", filter=Q(is_proposed=False, is_mandatory=True)),
            proposed=Count("id", filter=Q(is_proposed=True)),
        )
        .order_by("country__name")
    )
