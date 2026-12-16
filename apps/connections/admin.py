from django.contrib import admin

from .models import ConnectionHealth, ConsentRequest, DelegatedSession, TenantConsent


@admin.register(TenantConsent)
class TenantConsentAdmin(admin.ModelAdmin):
    list_display = ["tenant", "tenant_guid", "consented_at", "is_active", "revoked_at"]
    list_filter = ["is_active"]
    search_fields = ["tenant_guid", "tenant__customer__name"]
    # Consent is recorded by the callback after validating the returned tenant
    # against the engagement record; editing it by hand would defeat that check.
    readonly_fields = ["tenant_guid", "consented_at", "granted_scopes", "requested_by"]


@admin.register(ConsentRequest)
class ConsentRequestAdmin(admin.ModelAdmin):
    list_display = ["tenant", "engagement", "created_at", "expires_at", "used_at"]
    readonly_fields = ["state_token", "used_at"]


@admin.register(ConnectionHealth)
class ConnectionHealthAdmin(admin.ModelAdmin):
    list_display = ["tenant", "auth_tier", "service", "is_reachable", "checked_at"]
    list_filter = ["auth_tier", "service", "is_reachable"]
    readonly_fields = [f.name for f in ConnectionHealth._meta.fields]

    def has_add_permission(self, request):
        return False


@admin.register(DelegatedSession)
class DelegatedSessionAdmin(admin.ModelAdmin):
    list_display = ["tenant", "service", "signed_in_as", "started_at", "expires_at"]
    readonly_fields = ["started_at"]
