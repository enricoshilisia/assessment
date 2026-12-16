from django.contrib import admin

from .models import Country, JurisdictionRequirement, Regulation


@admin.register(Country)
class CountryAdmin(admin.ModelAdmin):
    list_display = ["iso2", "name", "region", "is_supported"]
    list_filter = ["is_supported", "region"]
    search_fields = ["iso2", "name"]


@admin.register(Regulation)
class RegulationAdmin(admin.ModelAdmin):
    list_display = [
        "short_name",
        "country",
        "domain",
        "regulator",
        "last_verified",
        "is_stale",
        "superseded_by",
    ]
    list_filter = ["country", "domain"]
    search_fields = ["short_name", "full_title", "regulator"]
    autocomplete_fields = ["superseded_by"]

    @admin.display(boolean=True, description="Stale")
    def is_stale(self, obj):
        return obj.is_stale

    def get_search_results(self, request, queryset, search_term):
        return super().get_search_results(request, queryset, search_term)


@admin.register(JurisdictionRequirement)
class JurisdictionRequirementAdmin(admin.ModelAdmin):
    list_display = [
        "canonical",
        "country",
        "regulation",
        "is_proposed",
        "is_mandatory",
        "weight_multiplier",
    ]
    list_filter = ["country", "is_proposed", "is_mandatory"]
    search_fields = ["canonical__code", "canonical__name", "obligation", "citation"]
    autocomplete_fields = ["canonical"]
