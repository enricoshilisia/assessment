"""Organisation and licensing collectors. BUILD_PLAN §6.1."""

from apps.collectors.azure.reference import home_country
from apps.collectors.base import UnauthorisedError
from apps.collectors.registry import register_collector

from .base import GraphCollector


@register_collector
class OrganizationCollector(GraphCollector):
    """The Phase 2 proof collector — first thing to work end to end."""

    key = "graph.organization"
    display_name = "Tenant organisation and data location"
    endpoint = "/organization"
    required_scopes = ["Organization.Read.All"]
    answers = ["SOV-001", "SOV-002", "DATA-001"]

    def collect(self, client, tenant):
        orgs = list(client.list("/organization"))
        if not orgs:
            return {"found": False}
        org = orgs[0]

        # preferredDataLocation is the multi-geo setting; countryLetterCode is
        # the tenant's registered country. They are different questions and
        # sovereignty findings depend on both (§6.1).
        user_count = client.count("/users", params={"$filter": "accountEnabled eq true"})

        home = home_country(tenant)
        registered = (org.get("countryLetterCode") or "").upper()
        return {
            "found": True,
            "home_country": home,
            # The tenant's registered country decides which Microsoft entity
            # contracts with it and, typically, its default data geography.
            "registered_in_home_country": bool(home) and registered == home,
            "display_name": org.get("displayName"),
            "tenant_id": org.get("id"),
            "country_code": org.get("countryLetterCode"),
            "preferred_data_location": org.get("preferredDataLocation"),
            "tenant_type": org.get("tenantType"),
            "created_at": org.get("createdDateTime"),
            "on_premises_sync_enabled": org.get("onPremisesSyncEnabled"),
            "verified_domains": [
                {"name": d.get("name"), "is_default": d.get("isDefault"), "type": d.get("type")}
                for d in org.get("verifiedDomains", [])
            ],
            "user_count": user_count,
        }


@register_collector
class SubscribedSkusCollector(GraphCollector):
    key = "graph.subscribed_skus"
    display_name = "Licence SKUs and service plans"
    endpoint = "/subscribedSkus"
    required_scopes = ["Organization.Read.All"]
    answers = ["OPS-010", "AI-001"]

    #: Service plan names that indicate a Copilot entitlement.
    COPILOT_PLANS = {"M365_COPILOT", "COPILOT_STUDIO", "MICROSOFT_365_COPILOT"}

    def collect(self, client, tenant):
        skus, copilot_skus = [], []
        for sku in client.list("/subscribedSkus"):
            prepaid = sku.get("prepaidUnits") or {}
            entry = {
                "sku_part_number": sku.get("skuPartNumber"),
                "sku_id": sku.get("skuId"),
                "enabled": prepaid.get("enabled", 0),
                "consumed": sku.get("consumedUnits", 0),
                "suspended": prepaid.get("suspended", 0),
                "warning": prepaid.get("warning", 0),
                "service_plans": [p.get("servicePlanName") for p in sku.get("servicePlans", [])],
            }
            entry["unassigned"] = max(entry["enabled"] - entry["consumed"], 0)
            skus.append(entry)
            if any(plan in self.COPILOT_PLANS for plan in entry["service_plans"]):
                copilot_skus.append(entry)

        total_enabled = sum(s["enabled"] for s in skus)
        total_consumed = sum(s["consumed"] for s in skus)
        return {
            "sku_count": len(skus),
            "total_enabled": total_enabled,
            "total_consumed": total_consumed,
            "total_unassigned": max(total_enabled - total_consumed, 0),
            "utilisation_pct": round(total_consumed / total_enabled * 100, 1)
            if total_enabled
            else 0,
            "has_copilot": bool(copilot_skus),
            "copilot_seats_purchased": sum(s["enabled"] for s in copilot_skus),
            "copilot_seats_consumed": sum(s["consumed"] for s in copilot_skus),
            "skus": skus,
        }


@register_collector
class DomainsCollector(GraphCollector):
    key = "graph.domains"
    display_name = "Verified and federated domains"
    endpoint = "/domains"
    required_scopes = ["Domain.Read.All"]
    answers = ["IAM-020", "SOV-006"]

    def collect(self, client, tenant):
        domains = [
            {
                "name": d.get("id"),
                "is_verified": d.get("isVerified"),
                "is_default": d.get("isDefault"),
                "authentication_type": d.get("authenticationType"),
                "is_federated": d.get("authenticationType") == "Federated",
            }
            for d in client.list("/domains")
        ]
        federated = [d for d in domains if d["is_federated"]]
        self._backfill_primary_domain(tenant, domains)
        return {
            "domain_count": len(domains),
            "federated_count": len(federated),
            # Federation moves authentication outside the tenant — a
            # jurisdictional exposure question, not just a config detail.
            "has_federation": bool(federated),
            "federated_domains": [d["name"] for d in federated],
            "domains": domains,
        }

    @staticmethod
    def _backfill_primary_domain(tenant, domains):
        """Fill in the tenant's domain if it was recorded by directory ID alone.

        A consultant can add a tenant knowing only its GUID, which is common
        where the customer has no custom domain. The Tier B sidecar does need a
        domain (it passes -Organization), so the first successful collection
        supplies it rather than requiring it up front.
        """
        if tenant.primary_domain:
            return
        default = next((d for d in domains if d.get("is_default")), None)
        verified = next((d for d in domains if d.get("is_verified")), None)
        chosen = (default or verified or {}).get("name")
        if chosen:
            tenant.primary_domain = chosen
            tenant.save(update_fields=["primary_domain", "updated_at"])


@register_collector
class DirectoryRolesCollector(GraphCollector):
    key = "graph.directory_roles"
    display_name = "Privileged directory role assignments"
    endpoint = "/directoryRoles"
    required_scopes = ["RoleManagement.Read.Directory"]
    answers = ["IAM-004", "IAM-005"]

    #: Roles whose holders can materially change the tenant's security posture.
    HIGH_PRIVILEGE = {
        "Global Administrator",
        "Privileged Role Administrator",
        "Security Administrator",
        "Exchange Administrator",
        "SharePoint Administrator",
        "User Administrator",
        "Conditional Access Administrator",
        "Application Administrator",
    }

    def collect(self, client, tenant):
        roles, high_privilege_members = [], set()
        for role in client.list("/directoryRoles"):
            members = list(client.list(f"/directoryRoles/{role['id']}/members"))
            name = role.get("displayName", "")
            entry = {
                "name": name,
                "member_count": len(members),
                "is_high_privilege": name in self.HIGH_PRIVILEGE,
                "members": [
                    {
                        "id": m.get("id"),
                        "upn": m.get("userPrincipalName"),
                        "type": m.get("@odata.type", "").rsplit(".", 1)[-1],
                    }
                    for m in members
                ],
            }
            roles.append(entry)
            if entry["is_high_privilege"]:
                high_privilege_members.update(m["id"] for m in entry["members"] if m["id"])

        global_admins = next(
            (r for r in roles if r["name"] == "Global Administrator"), {"member_count": 0}
        )
        privileged = self._classify_privileged(client, roles)
        return {
            "role_count": len(roles),
            "global_admin_count": global_admins["member_count"],
            # Microsoft's own guidance is fewer than five Global Administrators;
            # the scoring rule reads this rather than hardcoding the threshold.
            "distinct_high_privilege_principals": len(high_privilege_members),
            **privileged,
            "roles": roles,
        }

    def _classify_privileged(self, client, roles) -> dict:
        """Who holds high privilege: guests, workload identities, synced accounts.

        Role membership returns only default properties, so user type and sync
        state need one lookup per privileged user — a few dozen at most. A
        lookup that fails is counted as unknown, never as compliant.
        """
        guests, workloads, synced = set(), set(), set()
        users, unknown = {}, 0
        for role in roles:
            if not role["is_high_privilege"]:
                continue
            for member in role["members"]:
                if member["type"] == "servicePrincipal":
                    workloads.add(f"{role['name']}: {member['id']}")
                elif member["type"] == "user" and member["id"]:
                    users.setdefault(member["id"], member["upn"])

        for user_id, upn in users.items():
            try:
                user = client.get(
                    f"/users/{user_id}", params={"$select": "userType,onPremisesSyncEnabled"}
                )
            except UnauthorisedError:
                raise
            except Exception:
                unknown += 1
                continue
            if user.get("userType") == "Guest" or "#EXT#" in (upn or ""):
                guests.add(upn)
            if user.get("onPremisesSyncEnabled"):
                synced.add(upn)

        return {
            "privileged_user_count": len(users),
            "guest_privileged_count": len(guests),
            "guest_privileged_users": sorted(filter(None, guests)),
            "service_principal_privileged_count": len(workloads),
            "service_principal_privileged": sorted(workloads),
            "synced_privileged_count": len(synced),
            "synced_privileged_users": sorted(filter(None, synced)),
            "privileged_users_unverified": unknown,
        }
