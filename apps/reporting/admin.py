from django.contrib import admin

from .models import Report, ReportShare, ReportTemplate, ShareAccessLog


@admin.register(ReportTemplate)
class ReportTemplateAdmin(admin.ModelAdmin):
    list_display = ["name", "kind", "version", "is_default", "uploaded_by", "created_at"]
    list_filter = ["kind", "is_default"]


@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    list_display = [
        "reference",
        "engagement",
        "status",
        "version",
        "generated_by",
        "approved_by",
        "issued_at",
    ]
    list_filter = ["status"]
    search_fields = ["reference"]
    filter_horizontal = ["assessments"]
    # The snapshot is what makes an issued report immutable (§2.5).
    readonly_fields = ["snapshot", "reference", "issued_at", "approved_at"]


@admin.register(ReportShare)
class ReportShareAdmin(admin.ModelAdmin):
    list_display = ["report", "recipient_email", "expires_at", "download_count", "revoked_at"]
    readonly_fields = ["token", "download_count"]


@admin.register(ShareAccessLog)
class ShareAccessLogAdmin(admin.ModelAdmin):
    list_display = ["share", "action", "ip_address", "at"]
    list_filter = ["action"]
    readonly_fields = [f.name for f in ShareAccessLog._meta.fields]

    def has_add_permission(self, request):
        return False
