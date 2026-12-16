from django.contrib import admin

from .models import NarrativeBlock, PromptTemplate


@admin.register(PromptTemplate)
class PromptTemplateAdmin(admin.ModelAdmin):
    list_display = ["target", "version", "is_active", "max_tokens", "edited_by"]
    list_filter = ["target", "is_active"]


@admin.register(NarrativeBlock)
class NarrativeBlockAdmin(admin.ModelAdmin):
    list_display = ["target", "report", "provider", "is_reviewed", "has_unverified_numbers"]
    list_filter = ["target", "provider"]
    readonly_fields = [
        "content",
        "input_context",
        "unverified_numbers",
        "prompt_tokens",
        "completion_tokens",
    ]

    @admin.display(boolean=True, description="Reviewed")
    def is_reviewed(self, obj):
        return obj.is_reviewed

    @admin.display(boolean=True, description="Unverified numbers")
    def has_unverified_numbers(self, obj):
        return obj.has_unverified_numbers
