from django.contrib import admin

from .models import PortfolioSnapshot


@admin.register(PortfolioSnapshot)
class PortfolioSnapshotAdmin(admin.ModelAdmin):
    list_display = [
        "canonical_control",
        "country",
        "industry",
        "size_band",
        "failing_customers",
        "assessed_customers",
        "prevalence_pct",
        "is_publishable",
        "computed_at",
    ]
    list_filter = ["country", "industry", "size_band"]
    readonly_fields = [f.name for f in PortfolioSnapshot._meta.fields]

    @admin.display(description="Prevalence")
    def prevalence_pct(self, obj):
        return f"{obj.prevalence_pct}%"

    @admin.display(boolean=True, description="Meets n≥5")
    def is_publishable(self, obj):
        return obj.is_publishable

    def has_add_permission(self, request):
        return False
