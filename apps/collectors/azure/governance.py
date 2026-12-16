"""Policy, RBAC and governance hygiene. BUILD_PLAN §6.3b.

Approach ported from the Azure Governance Visualizer (§7.2): traversal batched
by scope, orphaned definition detection, and role assignment resolution. That is
field-hardened logic representing years of production use against large tenants.
"""

from collections import Counter

from apps.collectors.registry import register_collector

from .base import AzureCollector


@register_collector
class PolicyAssignmentsCollector(AzureCollector):
    key = "azure.policy_assignments"
    display_name = "Policy assignments and enforcement"
    endpoint = "/subscriptions/{id}/providers/Microsoft.Authorization/policyAssignments"
    answers = ["GOV-002", "GOV-003"]

    def collect(self, client, tenant):
        from azure.mgmt.resource import PolicyClient

        assignments, by_scope, not_enforced = [], Counter(), 0

        for subscription in self.subscriptions_in_scope(tenant):
            policy = PolicyClient(client, subscription.subscription_id)
            for assignment in policy.policy_assignments.list():
                scope = assignment.scope or ""
                # "DoNotEnforce" means the assignment reports but never blocks —
                # governance that is present but not actually enforced.
                enforcement = getattr(assignment, "enforcement_mode", None)
                entry = {
                    "name": assignment.name,
                    "display_name": assignment.display_name,
                    "policy_definition_name": (assignment.policy_definition_id or "").rsplit(
                        "/", 1
                    )[-1],
                    "scope": scope,
                    "scope_level": self._scope_level(scope),
                    "enforcement_mode": str(enforcement) if enforcement else None,
                    "is_enforced": str(enforcement) != "DoNotEnforce",
                    "subscription": subscription.display_name,
                }
                assignments.append(entry)
                by_scope[entry["scope_level"]] += 1
                not_enforced += not entry["is_enforced"]

        return {
            "assignment_count": len(assignments),
            "not_enforced_count": not_enforced,
            "enforced_count": len(assignments) - not_enforced,
            "by_scope_level": dict(by_scope),
            "assignments": assignments,
        }

    @staticmethod
    def _scope_level(scope: str) -> str:
        if "/managementGroups/" in scope:
            return "managementGroup"
        if "/resourceGroups/" in scope:
            return "resourceGroup"
        if scope.startswith("/subscriptions/"):
            return "subscription"
        return "resource"


@register_collector
class PolicyDefinitionsCollector(AzureCollector):
    key = "azure.policy_definitions"
    display_name = "Custom policy definitions"
    endpoint = "/subscriptions/{id}/providers/Microsoft.Authorization/policyDefinitions"
    answers = ["GOV-004"]

    def collect(self, client, tenant):
        from azure.mgmt.resource import PolicyClient

        definitions, assigned_ids = [], set()

        for subscription in self.subscriptions_in_scope(tenant):
            policy = PolicyClient(client, subscription.subscription_id)
            for assignment in policy.policy_assignments.list():
                if assignment.policy_definition_id:
                    assigned_ids.add(assignment.policy_definition_id.lower())
            for definition in policy.policy_definitions.list():
                definitions.append(
                    {
                        "name": definition.name,
                        "display_name": definition.display_name,
                        "id": definition.id,
                        "mode": definition.mode,
                        "subscription": subscription.display_name,
                    }
                )

        # An orphaned custom definition is authored governance that never took
        # effect — a maturity signal, not a security failure.
        orphaned = [d for d in definitions if (d["id"] or "").lower() not in assigned_ids]

        return {
            "custom_definition_count": len(definitions),
            "orphaned_count": len(orphaned),
            "orphaned": [d["display_name"] or d["name"] for d in orphaned[:50]],
            "definitions": definitions,
        }


@register_collector
class RbacAssignmentsCollector(AzureCollector):
    key = "azure.rbac_assignments"
    display_name = "Role assignments across scopes"
    endpoint = "/subscriptions/{id}/providers/Microsoft.Authorization/roleAssignments"
    answers = ["IAM-030", "IAM-031"]

    #: Roles that can grant further access or destroy resources.
    HIGH_PRIVILEGE_ROLES = {"Owner", "Contributor", "User Access Administrator"}

    def collect(self, client, tenant):
        from azure.mgmt.authorization import AuthorizationManagementClient

        assignments, by_role, by_principal_type = [], Counter(), Counter()
        role_names: dict[str, str] = {}

        for subscription in self.subscriptions_in_scope(tenant):
            auth = AuthorizationManagementClient(client, subscription.subscription_id)

            for definition in auth.role_definitions.list(
                scope=f"/subscriptions/{subscription.subscription_id}"
            ):
                role_names[definition.id.lower()] = definition.role_name

            for assignment in auth.role_assignments.list_for_subscription():
                role_id = (assignment.role_definition_id or "").lower()
                role_name = role_names.get(role_id, role_id.rsplit("/", 1)[-1])
                principal_type = getattr(assignment, "principal_type", None) or "Unknown"
                entry = {
                    "role": role_name,
                    "principal_id": assignment.principal_id,
                    "principal_type": str(principal_type),
                    "scope": assignment.scope,
                    "is_high_privilege": role_name in self.HIGH_PRIVILEGE_ROLES,
                    # A user assigned directly, rather than through a group, is
                    # the access-sprawl signature AzGovViz surfaces (§7.2).
                    "is_direct_user": str(principal_type) == "User",
                    "subscription": subscription.display_name,
                }
                assignments.append(entry)
                by_role[role_name] += 1
                by_principal_type[str(principal_type)] += 1

        owners = [a for a in assignments if a["role"] == "Owner"]
        return {
            "assignment_count": len(assignments),
            "owner_count": len(owners),
            "high_privilege_count": sum(1 for a in assignments if a["is_high_privilege"]),
            "direct_user_assignments": sum(1 for a in assignments if a["is_direct_user"]),
            "by_role": dict(by_role.most_common(25)),
            "by_principal_type": dict(by_principal_type),
            "assignments": assignments[:1000],
        }


@register_collector
class CostWasteCollector(AzureCollector):
    """Cost optimisation. BUILD_PLAN §6.3d.

    Not a security or sovereignty control, and included deliberately: it
    produces the findings clients act on fastest, and a report that identifies
    more annual waste than the assessment cost effectively pays for itself in
    the first meeting.
    """

    key = "azure.cost_waste"
    display_name = "Cost waste and orphaned resources"
    endpoint = "/subscriptions/{id}/resources"
    answers = ["OPS-040"]
    is_optional = True

    def collect(self, client, tenant):
        from azure.mgmt.compute import ComputeManagementClient
        from azure.mgmt.network import NetworkManagementClient

        unattached_disks, idle_public_ips, stopped_not_deallocated = [], [], []

        for subscription in self.subscriptions_in_scope(tenant):
            compute = ComputeManagementClient(client, subscription.subscription_id)
            network = NetworkManagementClient(client, subscription.subscription_id)

            for disk in compute.disks.list():
                if str(getattr(disk, "disk_state", "")) == "Unattached":
                    unattached_disks.append(
                        {
                            "name": disk.name,
                            "size_gb": disk.disk_size_gb,
                            "sku": getattr(getattr(disk, "sku", None), "name", None),
                            "location": disk.location,
                            "subscription": subscription.display_name,
                        }
                    )

            for ip in network.public_ip_addresses.list_all():
                if ip.ip_configuration is None:
                    idle_public_ips.append(
                        {
                            "name": ip.name,
                            "sku": getattr(getattr(ip, "sku", None), "name", None),
                            "location": ip.location,
                            "subscription": subscription.display_name,
                        }
                    )

            # "Stopped" is not "Deallocated": a stopped-but-allocated VM still
            # bills for compute. This one surprises customers every time.
            for vm in compute.virtual_machines.list_all():
                instance = compute.virtual_machines.instance_view(vm.id.split("/")[4], vm.name)
                power_states = [
                    s.code for s in (instance.statuses or []) if s.code.startswith("PowerState/")
                ]
                if "PowerState/stopped" in power_states:
                    stopped_not_deallocated.append(
                        {
                            "name": vm.name,
                            "size": getattr(getattr(vm, "hardware_profile", None), "vm_size", None),
                            "location": vm.location,
                            "subscription": subscription.display_name,
                        }
                    )

        return {
            "unattached_disk_count": len(unattached_disks),
            "unattached_disk_gb": sum(d["size_gb"] or 0 for d in unattached_disks),
            "idle_public_ip_count": len(idle_public_ips),
            "stopped_not_deallocated_count": len(stopped_not_deallocated),
            "total_waste_items": (
                len(unattached_disks) + len(idle_public_ips) + len(stopped_not_deallocated)
            ),
            "unattached_disks": unattached_disks,
            "idle_public_ips": idle_public_ips,
            "stopped_not_deallocated": stopped_not_deallocated,
        }
