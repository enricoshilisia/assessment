"""Framework authoring. BUILD_PLAN §2.1 — content, not code.

The nested inlines are the authoring surface: a Practice Lead builds pillars,
controls and scoring rules here without a deployment.
"""

from django.contrib import admin

from .models import Control, Framework, FrameworkStatus, Pillar, ScoringRule


class ScoringRuleInline(admin.TabularInline):
    model = ScoringRule
    extra = 1
    fields = ["order", "expression", "score", "severity", "finding_text", "recommendation"]
    ordering = ["order"]


class ControlInline(admin.TabularInline):
    model = Control
    extra = 0
    fields = ["order", "code", "name", "evidence_source", "collector_key", "payload_path", "weight"]
    ordering = ["order"]
    show_change_link = True


class PillarInline(admin.TabularInline):
    model = Pillar
    extra = 0
    fields = ["order", "code", "name", "weight", "scoring_model"]
    ordering = ["order"]
    show_change_link = True


@admin.register(Framework)
class FrameworkAdmin(admin.ModelAdmin):
    list_display = [
        "name",
        "version",
        "status",
        "scoring_model",
        "control_count",
        "unmapped_control_count",
        "published_at",
    ]
    list_filter = ["status", "scoring_model"]
    search_fields = ["name", "slug"]
    inlines = [PillarInline]
    readonly_fields = ["published_at", "published_by", "created_at", "updated_at"]

    @admin.display(description="Controls")
    def control_count(self, obj):
        return obj.control_count

    @admin.display(description="Unmapped")
    def unmapped_control_count(self, obj):
        return obj.unmapped_control_count

    def get_readonly_fields(self, request, obj=None):
        base = list(super().get_readonly_fields(request, obj))
        # A published version is immutable: assessments pin it, and editing would
        # retroactively change delivered reports (§2.5).
        if obj and obj.status == FrameworkStatus.PUBLISHED:
            base += ["slug", "version", "scoring_model"]
        return base


@admin.register(Pillar)
class PillarAdmin(admin.ModelAdmin):
    list_display = ["code", "name", "framework", "weight", "order"]
    list_filter = ["framework"]
    inlines = [ControlInline]


@admin.register(Control)
class ControlAdmin(admin.ModelAdmin):
    list_display = ["code", "name", "pillar", "evidence_source", "collector_key", "weight"]
    list_filter = ["evidence_source", "pillar__framework"]
    search_fields = ["code", "name", "collector_key"]
    inlines = [ScoringRuleInline]
