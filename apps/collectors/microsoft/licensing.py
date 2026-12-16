"""Per-user licence assignment.

graph.subscribed_skus answers "what does the customer own". This answers "who
holds it", which is the half needed to say anything about a renewal. Neither
alone supports a recommendation: 300 owned and 300 assigned looks fully utilised
right up until you learn 120 of the holders have not signed in this quarter.

Direct assignment versus group-based licensing matters here and is easy to miss.
A seat inherited from a group cannot be removed from the user — you remove them
from the group, or the next Entra reconciliation puts it straight back. A
reclaim list that does not distinguish the two produces work that silently
undoes itself.
"""

from __future__ import annotations

from apps.collectors.registry import register_collector

from .base import GraphCollector


@register_collector
class UserLicenceAssignmentCollector(GraphCollector):
    key = "usage.user_licences"
    display_name = "Per-user licence assignment"
    endpoint = "/users?$select=assignedLicenses,assignedPlans,signInActivity"
    required_scopes = ["User.Read.All", "Organization.Read.All", "AuditLog.Read.All"]

    #: signInActivity needs AuditLog.Read.All and an Entra ID P1 tenant. Without
    #: either, Graph rejects the whole $select rather than omitting the field,
    #: so the request is retried without it and the gap is recorded.
    SELECT_WITH_SIGNIN = (
        "id,userPrincipalName,displayName,accountEnabled,department,jobTitle,"
        "createdDateTime,assignedLicenses,assignedPlans,userType,signInActivity"
    )
    SELECT_BASIC = (
        "id,userPrincipalName,displayName,accountEnabled,department,jobTitle,"
        "createdDateTime,assignedLicenses,assignedPlans,userType"
    )

    def collect(self, client, tenant):
        sku_names = self._sku_lookup(client)

        sign_in_available = True
        try:
            rows = list(
                client.list("/users", params={"$select": self.SELECT_WITH_SIGNIN, "$top": "999"})
            )
        except Exception:
            sign_in_available = False
            rows = list(client.list("/users", params={"$select": self.SELECT_BASIC, "$top": "999"}))

        users = []
        for row in rows:
            assigned = row.get("assignedLicenses") or []
            sku_ids = [a.get("skuId") for a in assigned if a.get("skuId")]

            # An assignment carrying assignedByGroup came from a group and
            # cannot be removed on the user object.
            group_assigned = any(
                plan.get("assignedByGroup")
                for plan in (row.get("assignedPlans") or [])
                if isinstance(plan, dict)
            )

            sign_in = row.get("signInActivity") or {}
            users.append(
                {
                    "id": row.get("id"),
                    "upn": row.get("userPrincipalName"),
                    "display_name": row.get("displayName"),
                    "account_enabled": row.get("accountEnabled"),
                    "user_type": row.get("userType"),
                    "department": row.get("department"),
                    "job_title": row.get("jobTitle"),
                    "created_at": row.get("createdDateTime"),
                    "licence_count": len(sku_ids),
                    "sku_ids": sku_ids,
                    "sku_names": [sku_names.get(s, s) for s in sku_ids],
                    "group_assigned": group_assigned,
                    "last_sign_in": sign_in.get("lastSignInDateTime"),
                    "last_non_interactive_sign_in": sign_in.get("lastNonInteractiveSignInDateTime"),
                }
            )

        licensed = [u for u in users if u["licence_count"]]
        return {
            "user_count": len(users),
            "licensed_count": len(licensed),
            "unlicensed_count": len(users) - len(licensed),
            # A disabled account still holding a paid seat is the cleanest
            # reclaim there is: no user to consult, no change in service.
            "disabled_but_licensed_count": sum(
                1 for u in licensed if u["account_enabled"] is False
            ),
            "guest_licensed_count": sum(
                1 for u in licensed if (u["user_type"] or "").lower() == "guest"
            ),
            "group_assigned_count": sum(1 for u in licensed if u["group_assigned"]),
            "sign_in_data_available": sign_in_available,
            "sign_in_unavailable_reason": ""
            if sign_in_available
            else (
                "signInActivity was rejected. It requires AuditLog.Read.All and an "
                "Entra ID P1 or P2 tenant. Inactivity below falls back to workload "
                "activity from the usage reports, which is a weaker signal for "
                "accounts that hold a licence but use no Office workload."
            ),
            "users": users,
        }

    @staticmethod
    def _sku_lookup(client) -> dict[str, str]:
        """Map SKU GUIDs to their part numbers, so output is readable.

        Failure here is cosmetic — the collector falls back to bare GUIDs
        rather than losing the assignment data, which is the part that matters.
        """
        try:
            return {
                sku["skuId"]: sku.get("skuPartNumber", sku["skuId"])
                for sku in client.list("/subscribedSkus")
                if sku.get("skuId")
            }
        except Exception:
            return {}
