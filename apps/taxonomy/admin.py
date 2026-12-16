from django.contrib import admin

from .models import CanonicalControl, CanonicalDomain, ControlMapping


class ControlMappingInline(admin.TabularInline):
    model = ControlMapping
    extra = 0
    autocomplete_fields = ["control"]


@admin.register(CanonicalDomain)
class CanonicalDomainAdmin(admin.ModelAdmin):
    list_display = ["code", "name", "nist_function", "order", "control_count"]
    ordering = ["order"]

    @admin.display(description="Controls")
    def control_count(self, obj):
        return obj.controls.count()


@admin.register(CanonicalControl)
class CanonicalControlAdmin(admin.ModelAdmin):
    list_display = ["code", "name", "domain", "cis_ref", "nist_csf_ref", "is_api_observable"]
    list_filter = ["domain", "is_api_observable"]
    search_fields = ["code", "name", "cis_ref", "nist_csf_ref"]
    inlines = [ControlMappingInline]


@admin.register(ControlMapping)
class ControlMappingAdmin(admin.ModelAdmin):
    list_display = ["canonical", "control", "confidence"]
    list_filter = ["confidence"]
    autocomplete_fields = ["canonical", "control"]
