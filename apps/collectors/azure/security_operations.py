"""Defender for Cloud, Sentinel and Entra log export — Zero Trust SecOps.

"Assume breach" is only true if the evidence of a breach is being collected
somewhere someone looks. These collectors answer where it goes.
"""

from apps.collectors.registry import register_collector

from .base import AzureCollector
from .rest import arm_get, arm_list, props

PRICING_API = "2024-01-01"
COGNITIVE_API = "2024-10-01"
WORKSPACE_API = "2023-09-01"
SENTINEL_API = "2024-03-01"
AADIAM_API = "2017-04-01"


@register_collector
class DefenderPlansCollector(AzureCollector):
    key = "azure.defender_plans"
    display_name = "Defender for Cloud plans"
    endpoint = "/subscriptions/{id}/providers/Microsoft.Security/pricings"
    answers = ["SEC-007"]

    def collect(self, client, tenant):
        rows = []
        for subscription in self.subscriptions_in_scope(tenant):
            base = f"/subscriptions/{subscription.subscription_id}/providers"
            plans = {
                p.get("name"): props(p).get("pricingTier")
                for p in arm_list(client, f"{base}/Microsoft.Security/pricings", PRICING_API)
            }
            ai_accounts = [
                a
                for a in arm_list(
                    client, f"{base}/Microsoft.CognitiveServices/accounts", COGNITIVE_API
                )
                if str(a.get("kind", "")).lower() in ("openai", "aiservices")
            ]
            rows.append(
                {
                    "subscription": subscription.display_name,
                    "cspm": plans.get("CloudPosture") == "Standard",
                    "servers": plans.get("VirtualMachines") == "Standard",
                    "storage": plans.get("StorageAccounts") == "Standard",
                    "key_vault": plans.get("KeyVaults") == "Standard",
                    "arm": plans.get("Arm") == "Standard",
                    "ai": plans.get("AI") == "Standard",
                    "hosts_ai": bool(ai_accounts),
                }
            )

        def without(plan):
            return [r["subscription"] for r in rows if not r[plan]]

        ai_unprotected = [r["subscription"] for r in rows if r["hosts_ai"] and not r["ai"]]
        return {
            "subscription_count": len(rows),
            "subscriptions_without_cspm": len(without("cspm")),
            "subscriptions_without_cspm_names": without("cspm"),
            "subscriptions_without_servers": len(without("servers")),
            "subscriptions_hosting_ai": sum(1 for r in rows if r["hosts_ai"]),
            "ai_subscriptions_without_defender": len(ai_unprotected),
            "ai_subscriptions_without_defender_names": ai_unprotected,
            "subscriptions": rows,
        }


@register_collector
class SentinelCollector(AzureCollector):
    key = "azure.sentinel"
    display_name = "Microsoft Sentinel workspaces and connectors"
    endpoint = "/subscriptions/{id}/providers/Microsoft.OperationalInsights/workspaces"
    answers = ["SEC-006", "OPS-020"]

    #: Connector kinds, by the signal they carry.
    ENTRA = {"AzureActiveDirectory"}
    XDR = {"MicrosoftThreatProtection"}
    OFFICE = {"Office365"}

    def collect(self, client, tenant):
        workspaces, sentinel, kinds = [], [], set()
        for subscription in self.subscriptions_in_scope(tenant):
            workspaces += arm_list(
                client,
                f"/subscriptions/{subscription.subscription_id}/providers/"
                f"Microsoft.OperationalInsights/workspaces",
                WORKSPACE_API,
            )

        for workspace in workspaces:
            base = f"{workspace.get('id')}/providers/Microsoft.SecurityInsights"
            if not arm_list(client, f"{base}/onboardingStates", SENTINEL_API):
                continue
            connectors = arm_list(client, f"{base}/dataConnectors", SENTINEL_API)
            workspace_kinds = sorted({str(c.get("kind")) for c in connectors})
            kinds.update(workspace_kinds)
            sentinel.append(
                {
                    "name": workspace.get("name"),
                    "location": workspace.get("location"),
                    "retention_days": props(workspace).get("retentionInDays"),
                    "connectors": workspace_kinds,
                }
            )

        return {
            "workspace_count": len(workspaces),
            "sentinel_workspace_count": len(sentinel),
            "has_entra_connector": bool(kinds & self.ENTRA),
            "has_xdr_connector": bool(kinds & self.XDR),
            "has_office_connector": bool(kinds & self.OFFICE),
            "connector_kinds": sorted(kinds),
            "sentinel_workspaces": sentinel,
        }


@register_collector
class EntraDiagnosticSettingsCollector(AzureCollector):
    """Whether Entra sign-in and audit logs outlive Entra's own 30-day retention."""

    key = "entra.diagnostic_settings"
    display_name = "Entra ID log export"
    endpoint = "/providers/microsoft.aadiam/diagnosticSettings"
    answers = ["OPS-020", "SEC-006"]
    required_roles = ["Security Reader or Global Reader (Entra)"]
    is_optional = True

    def collect(self, client, tenant):
        page = arm_get(client, "/providers/microsoft.aadiam/diagnosticSettings", AADIAM_API)
        settings = (page or {}).get("value") or []
        enabled = set()
        for setting in settings:
            for log in props(setting).get("logs") or []:
                if log.get("enabled"):
                    enabled.add(log.get("category"))
        return {
            "setting_count": len(settings),
            "categories_exported": sorted(enabled),
            "sign_in_logs_exported": "SignInLogs" in enabled,
            "audit_logs_exported": "AuditLogs" in enabled,
            "to_log_analytics": any(props(s).get("workspaceId") for s in settings),
        }
