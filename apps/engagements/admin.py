from django.contrib import admin

from .models import Assessment, Engagement


class AssessmentInline(admin.TabularInline):
    model = Assessment
    extra = 0
    fields = ["framework", "tenant", "status", "overall_score", "verdict"]
    show_change_link = True


@admin.register(Engagement)
class EngagementAdmin(admin.ModelAdmin):
    list_display = ["reference", "customer", "title", "country", "status", "lead"]
    list_filter = ["status", "country"]
    search_fields = ["reference", "title", "customer__name"]
    filter_horizontal = ["team"]
    inlines = [AssessmentInline]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(Assessment)
class AssessmentAdmin(admin.ModelAdmin):
    list_display = [
        "engagement",
        "framework",
        "tenant",
        "status",
        "overall_score",
        "verdict",
        "completed_at",
    ]
    list_filter = ["status", "framework"]
    filter_horizontal = ["scope_pillars"]
    readonly_fields = ["started_at", "completed_at", "created_at", "updated_at"]
