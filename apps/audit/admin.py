from django.contrib import admin

from .models import AuditEvent


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = ["at", "actor_label", "action", "target_label", "ip_address"]
    list_filter = ["action", "at"]
    search_fields = ["actor_label", "action", "target_label"]
    date_hierarchy = "at"

    # Read-only throughout: the log is append-only (BUILD_PLAN §4).
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields]
