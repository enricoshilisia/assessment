"""Management group topology — the landing zone structural fingerprint.

BUILD_PLAN §6.3b, §7.1. Reader at Tenant Root Group scope is mandatory here:
subscription-level Reader makes management groups invisible and there is no
landing zone assessment at all, not a degraded one (§16).
"""

from apps.collectors.base import UnauthorisedError
from apps.collectors.registry import register_collector

from .base import AzureCollector


@register_collector
class ManagementGroupsCollector(AzureCollector):
    key = "azure.management_groups"
    display_name = "Management group hierarchy"
    endpoint = "/providers/Microsoft.Management/managementGroups"
    answers = ["OPS-002", "GOV-001"]

    def collect(self, client, tenant):
        from azure.mgmt.managementgroups import ManagementGroupsAPI

        api = ManagementGroupsAPI(client)

        # Root Management Group Id equals the Tenant Id.
        try:
            root = api.management_groups.get(
                group_id=tenant.tenant_id, expand="children", recurse=True
            )
        except Exception as exc:
            raise UnauthorisedError(
                "Could not read the tenant root management group. Reader at Tenant Root "
                "Group scope is required — Reader on individual subscriptions is not "
                "sufficient and yields no landing zone assessment.",
                missing_roles=["Reader @ Tenant Root Group"],
                remediation=(
                    f"az role assignment create --assignee {{CPS_APP_ID}} --role Reader "
                    f'--scope "/providers/Microsoft.Management/managementGroups/'
                    f'{tenant.tenant_id}"'
                ),
            ) from exc

        tree = self._walk(root)
        flat = list(self._flatten(tree))
        subscriptions = [n for n in flat if n["type"] == "subscription"]
        groups = [n for n in flat if n["type"] == "managementGroup"]

        return {
            "root_id": root.name,
            "root_display_name": root.display_name,
            "management_group_count": len(groups),
            "subscription_count": len(subscriptions),
            "max_depth": max((n["depth"] for n in flat), default=0),
            "tree": tree,
            "groups": groups,
            "subscription_placement": [
                {
                    "subscription_id": s["id"].rsplit("/", 1)[-1],
                    "name": s["name"],
                    "parent": s["parent"],
                }
                for s in subscriptions
            ],
        }

    def _walk(self, node, depth: int = 0, parent: str | None = None) -> dict:
        children = getattr(node, "children", None) or []
        return {
            "id": getattr(node, "id", ""),
            "name": getattr(node, "name", ""),
            "display_name": getattr(node, "display_name", ""),
            "type": "subscription"
            if "/subscriptions" in (getattr(node, "type", "") or "")
            else "managementGroup",
            "depth": depth,
            "parent": parent,
            "children": [
                self._walk(child, depth + 1, getattr(node, "name", "")) for child in children
            ],
        }

    def _flatten(self, node):
        yield {k: v for k, v in node.items() if k != "children"}
        for child in node.get("children", []):
            yield from self._flatten(child)
