"""Azure network security — the Zero Trust Network pillar.

Everything here reads with the Reader role already required at Tenant Root
Group. A control only bites where the resource exists: an estate with no
Application Gateway has no WAF to misconfigure, and that is a pass, not a gap.
"""

from apps.collectors.registry import register_collector

from .base import AzureCollector
from .rest import arm_list, props

NETWORK_API = "2024-05-01"
FRONT_DOOR_WAF_API = "2024-02-01"
DIAGNOSTICS_API = "2021-05-01-preview"

#: Ports whose exposure to the internet is the classic ransomware entry point.
MANAGEMENT_PORTS = {22, 3389, 5985, 5986}
INTERNET_SOURCES = {"*", "internet", "0.0.0.0/0", "any"}


def _port_ranges(rule: dict) -> list[str]:
    ranges = list(rule.get("destinationPortRanges") or [])
    if rule.get("destinationPortRange"):
        ranges.append(rule["destinationPortRange"])
    return ranges


def _exposes_management_port(ranges: list[str]) -> bool:
    for text in ranges:
        text = str(text).strip()
        if text == "*":
            return True
        if "-" in text:
            low, _, high = text.partition("-")
            if (
                low.isdigit()
                and high.isdigit()
                and any(int(low) <= port <= int(high) for port in MANAGEMENT_PORTS)
            ):
                return True
        elif text.isdigit() and int(text) in MANAGEMENT_PORTS:
            return True
    return False


def _rule_sets(policy_props: dict) -> set[str]:
    managed = policy_props.get("managedRules") or {}
    return {str(r.get("ruleSetType") or "") for r in managed.get("managedRuleSets") or []}


@register_collector
class NetworkSecurityCollector(AzureCollector):
    key = "azure.network_security"
    display_name = "Firewalls, WAF, DDoS and exposed management ports"
    endpoint = "/subscriptions/{id}/providers/Microsoft.Network/*"
    answers = ["NET-002", "NET-004", "NET-010", "NET-011", "NET-012", "NET-013", "NET-014"]

    def collect(self, client, tenant):
        firewalls, firewall_policies, gateways, appgw_wafs, fd_wafs = [], [], [], [], []
        public_ips, vnets, exposed_rules, route_tables = [], [], [], []

        for subscription in self.subscriptions_in_scope(tenant):
            base = f"/subscriptions/{subscription.subscription_id}/providers"

            def listing(resource_type, api=NETWORK_API, base=base):
                return arm_list(client, f"{base}/{resource_type}", api)

            firewalls += listing("Microsoft.Network/azureFirewalls")
            firewall_policies += listing("Microsoft.Network/firewallPolicies")
            gateways += listing("Microsoft.Network/applicationGateways")
            appgw_wafs += listing(
                "Microsoft.Network/ApplicationGatewayWebApplicationFirewallPolicies"
            )
            fd_wafs += listing(
                "Microsoft.Network/frontDoorWebApplicationFirewallPolicies", FRONT_DOOR_WAF_API
            )
            public_ips += listing("Microsoft.Network/publicIPAddresses")
            vnets += listing("Microsoft.Network/virtualNetworks")
            route_tables += listing("Microsoft.Network/routeTables")

            for nsg in listing("Microsoft.Network/networkSecurityGroups"):
                for rule in props(nsg).get("securityRules") or []:
                    rule_props = props(rule)
                    sources = {
                        str(s).lower()
                        for s in [
                            rule_props.get("sourceAddressPrefix"),
                            *(rule_props.get("sourceAddressPrefixes") or []),
                        ]
                        if s
                    }
                    if (
                        rule_props.get("direction") == "Inbound"
                        and rule_props.get("access") == "Allow"
                        and sources & INTERNET_SOURCES
                        and _exposes_management_port(_port_ranges(rule_props))
                    ):
                        exposed_rules.append(f"{nsg.get('name')}/{rule.get('name')}")

        policy_by_id = {p.get("id", "").lower(): props(p) for p in firewall_policies}
        firewall_rows = []
        for firewall in firewalls:
            fw = props(firewall)
            policy = policy_by_id.get(
                ((fw.get("firewallPolicy") or {}).get("id") or "").lower(), {}
            )
            threat_intel = policy.get("threatIntelMode") or fw.get("threatIntelMode") or "Off"
            firewall_rows.append(
                {
                    "name": firewall.get("name"),
                    "sku": (fw.get("sku") or {}).get("tier"),
                    "threat_intel_mode": threat_intel,
                    "idps_mode": (policy.get("intrusionDetection") or {}).get("mode") or "Off",
                    "tls_inspection": bool(
                        (policy.get("transportSecurity") or {}).get("certificateAuthority")
                    ),
                }
            )

        appgw_rows = [
            {
                "name": w.get("name"),
                "mode": (props(w).get("policySettings") or {}).get("mode"),
                "enabled": (props(w).get("policySettings") or {}).get("state") == "Enabled",
                "request_body_check": bool(
                    (props(w).get("policySettings") or {}).get("requestBodyCheck")
                ),
                "rule_sets": sorted(_rule_sets(props(w))),
                "associated": bool(props(w).get("applicationGateways")),
            }
            for w in appgw_wafs
        ]
        fd_rows = [
            {
                "name": w.get("name"),
                "mode": (props(w).get("policySettings") or {}).get("mode"),
                "enabled": (props(w).get("policySettings") or {}).get("enabledState") == "Enabled",
                "request_body_check": (props(w).get("policySettings") or {}).get("requestBodyCheck")
                != "Disabled",
                "rule_sets": sorted(_rule_sets(props(w))),
            }
            for w in fd_wafs
        ]
        waf_rows = [*appgw_rows, *fd_rows]

        # Gateways on the WAF tier with neither a policy nor legacy WAF config.
        unprotected_gateways = [
            g.get("name")
            for g in gateways
            if not (props(g).get("firewallPolicy") or {}).get("id")
            and not (props(g).get("webApplicationFirewallConfiguration") or {}).get("enabled")
        ]

        protected_vnets = sum(1 for v in vnets if props(v).get("enableDdosProtection"))
        ip_protected = sum(
            1
            for ip in public_ips
            if (props(ip).get("ddosSettings") or {}).get("protectionMode") == "Enabled"
        )
        default_to_appliance = any(
            props(route).get("addressPrefix") == "0.0.0.0/0"
            and props(route).get("nextHopType") == "VirtualAppliance"
            for table in route_tables
            for route in props(table).get("routes") or []
        )

        diagnostics_missing = []
        for resource in [*firewalls, *gateways]:
            settings = arm_list(
                client,
                f"{resource.get('id')}/providers/Microsoft.Insights/diagnosticSettings",
                DIAGNOSTICS_API,
            )
            if not settings:
                diagnostics_missing.append(resource.get("name"))

        return {
            "firewall_count": len(firewalls),
            "firewalls": firewall_rows,
            "firewalls_threat_intel_not_deny": sum(
                1 for f in firewall_rows if f["threat_intel_mode"] != "Deny"
            ),
            "firewalls_idps_not_deny": sum(1 for f in firewall_rows if f["idps_mode"] != "Deny"),
            "firewalls_without_tls_inspection": sum(
                1 for f in firewall_rows if not f["tls_inspection"]
            ),
            "application_gateway_count": len(gateways),
            "gateways_without_waf": len(unprotected_gateways),
            "gateways_without_waf_names": unprotected_gateways,
            "waf_policy_count": len(waf_rows),
            "front_door_waf_count": len(fd_rows),
            "waf_not_prevention": sum(
                1 for w in waf_rows if w["mode"] != "Prevention" or not w["enabled"]
            ),
            "waf_not_prevention_names": [
                w["name"] for w in waf_rows if w["mode"] != "Prevention" or not w["enabled"]
            ],
            "waf_without_body_inspection": sum(1 for w in waf_rows if not w["request_body_check"]),
            "waf_without_default_rules": sum(
                1
                for w in waf_rows
                if not any("default" in r.lower() or r.upper() == "OWASP" for r in w["rule_sets"])
            ),
            "waf_without_bot_rules": sum(
                1 for w in waf_rows if not any("bot" in r.lower() for r in w["rule_sets"])
            ),
            "public_ip_count": len(public_ips),
            "vnet_count": len(vnets),
            "ddos_protected_vnet_count": protected_vnets,
            "ddos_protected_ip_count": ip_protected,
            "has_ddos_protection": bool(protected_vnets or ip_protected),
            "default_route_to_appliance": default_to_appliance,
            "exposed_management_rule_count": len(exposed_rules),
            "exposed_management_rules": exposed_rules[:50],
            "security_devices_without_diagnostics": len(diagnostics_missing),
            "security_devices_without_diagnostics_names": diagnostics_missing,
        }
