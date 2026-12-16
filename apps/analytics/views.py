from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import TemplateView

from apps.customers.models import Industry
from apps.jurisdictions.models import Country

from .services import gap_prevalence, overview


class DashboardView(LoginRequiredMixin, TemplateView):
    """The §9a CPS overview and §9b cross-customer gap analysis."""

    template_name = "analytics/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["overview"] = overview()

        country = Country.objects.filter(iso2=self.request.GET.get("country", "")).first()
        industry = Industry.objects.filter(slug=self.request.GET.get("industry", "")).first()
        size_band = self.request.GET.get("size_band") or None

        context["gaps"] = gap_prevalence(country=country, industry=industry, size_band=size_band)
        context["countries"] = Country.objects.filter(is_supported=True)
        context["industries"] = Industry.objects.all()
        context["filters"] = {
            "country": country.iso2 if country else "",
            "industry": industry.slug if industry else "",
            "size_band": size_band or "",
        }
        return context


class ConnectionHealthBoardView(LoginRequiredMixin, TemplateView):
    """Tenants with failing collectors or missing roles (§9a)."""

    template_name = "analytics/connection_health.html"

    def get_context_data(self, **kwargs):
        from apps.connections.models import ConnectionHealth
        from apps.customers.models import CustomerTenant

        context = super().get_context_data(**kwargs)
        tenants = CustomerTenant.objects.select_related("customer").filter(is_active=True)

        rows = []
        for tenant in tenants:
            latest = {}
            for check in ConnectionHealth.objects.filter(tenant=tenant).order_by("-checked_at"):
                latest.setdefault((check.auth_tier, check.service), check)
            checks = list(latest.values())
            rows.append(
                {
                    "tenant": tenant,
                    "is_connected": tenant.is_connected,
                    "checks": sorted(checks, key=lambda c: (c.auth_tier, c.service)),
                    "failing": [c for c in checks if not c.is_reachable],
                    "last_checked": max((c.checked_at for c in checks), default=None),
                }
            )

        # Problems first — this board exists to be scanned, not read.
        rows.sort(key=lambda r: (r["is_connected"], -len(r["failing"])))
        context["rows"] = rows
        return context
