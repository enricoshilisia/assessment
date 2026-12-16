from django.contrib import admin

from .models import (
    CollectionRun,
    CollectorResult,
    DataQualityFlag,
    LandingZonePattern,
)


class CollectorResultInline(admin.TabularInline):
    model = CollectorResult
    extra = 0
    fields = ["collector_key", "service", "status", "duration_ms", "error_detail"]
    readonly_fields = fields
    can_delete = False


@admin.register(CollectionRun)
class CollectionRunAdmin(admin.ModelAdmin):
    list_display = ["id", "tenant", "status", "triggered_by", "started_at", "finished_at"]
    list_filter = ["status"]
    readonly_fields = ["summary", "celery_task_id", "created_at", "updated_at"]
    inlines = [CollectorResultInline]


@admin.register(CollectorResult)
class CollectorResultAdmin(admin.ModelAdmin):
    list_display = ["collector_key", "run", "status", "duration_ms", "collected_at"]
    list_filter = ["status", "service", "auth_tier"]
    search_fields = ["collector_key"]
    readonly_fields = ["payload", "raw_response"]


@admin.register(DataQualityFlag)
class DataQualityFlagAdmin(admin.ModelAdmin):
    list_display = ["description", "run", "severity", "resolved_by"]
    list_filter = ["severity"]


@admin.register(LandingZonePattern)
class LandingZonePatternAdmin(admin.ModelAdmin):
    list_display = ["run", "pattern", "confidence", "topology", "deployment_method", "mg_depth"]
    list_filter = ["pattern", "topology", "deployment_method"]
    readonly_fields = ["evidence", "drift_summary"]
