from django.contrib import admin

from .models import SkuPosition, UsageRun, UserUsage


class SkuPositionInline(admin.TabularInline):
    model = SkuPosition
    extra = 0
    #: Only pricing is editable. Everything else was read from an API and
    #: editing it here would silently break the provenance the report claims.
    readonly_fields = ("sku_part_number", "purchased", "assigned", "active", "reclaimable")
    fields = readonly_fields + ("unit_price_monthly", "currency", "renewal_date")


@admin.register(UsageRun)
class UsageRunAdmin(admin.ModelAdmin):
    list_display = (
        "tenant",
        "collected_at",
        "licensed_users",
        "active_users",
        "reclaimable_seats",
        "names_concealed",
    )
    list_filter = ("names_concealed", "sign_in_data_available", "collected_at")
    search_fields = ("tenant__customer__name",)
    date_hierarchy = "collected_at"
    inlines = [SkuPositionInline]
    readonly_fields = (
        "tenant",
        "collection_run",
        "collected_at",
        "total_users",
        "licensed_users",
        "active_users",
        "reclaimable_seats",
        "names_concealed",
        "sign_in_data_available",
        "coverage_notes",
    )


@admin.register(UserUsage)
class UserUsageAdmin(admin.ModelAdmin):
    list_display = (
        "upn",
        "run",
        "licence_count",
        "days_inactive",
        "reclaim_category",
        "block_reason",
    )
    list_filter = ("reclaim_category", "block_reason", "litigation_hold", "mailbox_type")
    search_fields = ("upn", "display_name", "department")
    readonly_fields = ("run", "upn", "sources")
