from django.contrib import admin

from .models import Finding, LatentFinding, ScoreOverride


class ScoreOverrideInline(admin.TabularInline):
    model = ScoreOverride
    extra = 0
    readonly_fields = ["old_score", "old_severity", "overridden_by", "created_at"]


@admin.register(Finding)
class FindingAdmin(admin.ModelAdmin):
    list_display = [
        "control",
        "assessment",
        "final_severity",
        "final_score",
        "provenance",
        "is_blocking",
        "is_resolved",
    ]
    list_filter = ["final_severity", "provenance", "is_blocking", "is_resolved"]
    search_fields = ["title", "control__code"]
    inlines = [ScoreOverrideInline]
    # The machine score is the record of what the collectors actually said and
    # must survive any later override (§2.6).
    readonly_fields = ["machine_score", "machine_severity", "created_at", "updated_at"]


@admin.register(LatentFinding)
class LatentFindingAdmin(admin.ModelAdmin):
    list_display = [
        "canonical_control",
        "tenant",
        "severity",
        "detected_at",
        "dismissed_by",
        "promoted_to",
    ]
    list_filter = ["severity"]
    readonly_fields = ["detected_at"]


@admin.register(ScoreOverride)
class ScoreOverrideAdmin(admin.ModelAdmin):
    list_display = ["finding", "old_severity", "new_severity", "overridden_by", "created_at"]
    readonly_fields = [f.name for f in ScoreOverride._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
