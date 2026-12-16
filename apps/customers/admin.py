from django.contrib import admin

from .models import AzureSubscription, Customer, CustomerContact, CustomerTenant, Industry


class ContactInline(admin.TabularInline):
    model = CustomerContact
    extra = 0


class TenantInline(admin.TabularInline):
    model = CustomerTenant
    extra = 0
    fields = ["label", "tenant_id", "primary_domain", "is_default", "is_active"]


class SubscriptionInline(admin.TabularInline):
    model = AzureSubscription
    extra = 0
    fields = ["subscription_id", "display_name", "state", "is_in_scope"]


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ["name", "country", "industry", "size_band", "is_group", "parent", "is_active"]
    list_filter = ["country", "industry", "size_band", "is_group", "is_active"]
    search_fields = ["name", "legal_name", "slug"]
    prepopulated_fields = {"slug": ("name",)}
    inlines = [ContactInline, TenantInline]


@admin.register(CustomerTenant)
class CustomerTenantAdmin(admin.ModelAdmin):
    list_display = ["label", "customer", "tenant_id", "primary_domain", "is_connected"]
    list_filter = ["is_active", "is_default"]
    search_fields = ["tenant_id", "primary_domain", "customer__name"]
    inlines = [SubscriptionInline]

    @admin.display(boolean=True, description="Consented")
    def is_connected(self, obj):
        return obj.is_connected


@admin.register(Industry)
class IndustryAdmin(admin.ModelAdmin):
    list_display = ["name", "code", "slug"]
    prepopulated_fields = {"slug": ("name",)}
