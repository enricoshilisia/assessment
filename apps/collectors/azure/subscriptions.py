"""Estate scope and resource residency. BUILD_PLAN §6.3."""

from collections import Counter

from apps.collectors.registry import register_collector

from .base import AzureCollector
from .reference import country_for_region, is_in_country, unknown_regions


@register_collector
class SubscriptionsCollector(AzureCollector):
    key = "azure.subscriptions"
    display_name = "Azure subscriptions"
    endpoint = "/subscriptions"
    answers = ["OPS-001"]

    def collect(self, client, tenant):
        from azure.mgmt.resource import SubscriptionClient

        subscription_client = SubscriptionClient(client)
        discovered = []
        for subscription in subscription_client.subscriptions.list():
            discovered.append(
                {
                    "subscription_id": subscription.subscription_id,
                    "display_name": subscription.display_name,
                    "state": str(subscription.state) if subscription.state else None,
                }
            )

        if not discovered:
            self._refuse_empty(client, tenant)

        # Keep the platform's record of the estate in step with reality, so a
        # consultant scoping the next run sees subscriptions added since the
        # last one rather than a stale list.
        self._sync(tenant, discovered)

        return {
            "subscription_count": len(discovered),
            "enabled_count": sum(1 for s in discovered if s["state"] == "Enabled"),
            "subscriptions": discovered,
        }

    @staticmethod
    def _refuse_empty(client, tenant):
        """Distinguish "no role assigned" from "no subscriptions exist".

        ARM lists only the subscriptions the caller holds a role on, and returns
        HTTP 200 with an empty collection when it holds none. An empty list is
        therefore ambiguous, and reporting it as a successful zero is the same
        silent gap this platform refuses everywhere else — a tenant with no
        access would look identical to a tenant with no Azure estate.

        Reading the tenant root management group disambiguates: reachable means
        the estate really is empty; denied means no role assignment exists.
        """
        from apps.collectors.base import UnauthorisedError
        from apps.collectors.health import azure_reader_command

        try:
            from azure.mgmt.managementgroups import ManagementGroupsAPI

            ManagementGroupsAPI(client).management_groups.get(group_id=tenant.tenant_id)
        except Exception as exc:
            raise UnauthorisedError(
                "ARM returned no subscriptions and the tenant root management group "
                "is not readable, so the application holds no Azure role assignment "
                "in this tenant. Admin consent grants Microsoft Graph permissions "
                "only — Azure RBAC is separate and must be assigned explicitly. "
                "This is an access gap, not an empty Azure estate.",
                missing_roles=["Reader @ Tenant Root Group"],
                remediation=azure_reader_command(tenant.tenant_id),
            ) from exc

        # Root MG readable, no subscriptions: genuinely an empty estate.
        return

    @staticmethod
    def _sync(tenant, discovered):
        from apps.customers.models import AzureSubscription

        for entry in discovered:
            AzureSubscription.objects.update_or_create(
                tenant=tenant,
                subscription_id=entry["subscription_id"],
                defaults={
                    "display_name": entry["display_name"] or "",
                    "state": entry["state"] or "",
                },
            )


@register_collector
class ResourceRegionsCollector(AzureCollector):
    """Data residency, per resource. BUILD_PLAN §6.3."""

    key = "azure.resource_regions"
    display_name = "Resource residency by region"
    endpoint = "/subscriptions/{id}/resources"
    answers = ["SOV-003", "SOV-004", "DATA-010"]

    def collect(self, client, tenant):
        from azure.mgmt.resource import ResourceManagementClient

        home_country = (tenant.customer.country.iso2 or "").upper()
        by_region, by_type, by_country = Counter(), Counter(), Counter()
        total = out_of_country = 0

        for subscription in self.subscriptions_in_scope(tenant):
            resources = ResourceManagementClient(client, subscription.subscription_id)
            for resource in resources.resources.list():
                location = resource.location or ""
                if not location or location == "global":
                    # Global resources have no residency question to answer.
                    continue
                total += 1
                by_region[location] += 1
                by_type[resource.type] += 1
                country = country_for_region(location)
                by_country[country or "unknown"] += 1
                if home_country and not is_in_country(location, home_country):
                    out_of_country += 1

        return {
            "total_resources": total,
            "home_country": home_country,
            "resources_outside_home_country": out_of_country,
            "outside_home_country_pct": round(out_of_country / total * 100, 1) if total else 0,
            "distinct_regions": len(by_region),
            "regions": [{"region": r, "count": n} for r, n in by_region.most_common()],
            "countries": [{"country": c, "count": n} for c, n in by_country.most_common()],
            "top_resource_types": [{"type": t, "count": n} for t, n in by_type.most_common(25)],
            "unknown_regions": unknown_regions(by_region),
        }
