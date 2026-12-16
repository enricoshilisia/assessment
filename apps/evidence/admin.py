from django.contrib import admin

from .models import ConsultantAssertion, Evidence


@admin.register(Evidence)
class EvidenceAdmin(admin.ModelAdmin):
    list_display = ["canonical_control", "tenant", "source", "collected_at", "is_current"]
    list_filter = ["source", "is_current"]
    search_fields = ["canonical_control__code", "tenant__customer__name"]
    # Evidence is superseded, never edited — a reassessment diff depends on the
    # superseded value surviving intact.
    readonly_fields = ["payload", "collected_at", "collector_result"]


@admin.register(ConsultantAssertion)
class ConsultantAssertionAdmin(admin.ModelAdmin):
    list_display = ["field_key", "engagement", "answer", "stated_by", "as_of"]
    list_filter = ["field_key", "answer"]
