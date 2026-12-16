"""Simulated tenants for the Zero Trust Devices, Data, SecOps and Network pillars.

Each scenario is what the real APIs would return: Graph routes, ARM routes,
the JSON each PowerShell sidecar script emits, and public DNS. The collectors
run unmodified against them, so the framework's expressions are checked
against genuine payload shapes rather than hand-written dicts.

The identity half of each tenant lives in test_zero_trust.py; ``weak()`` and
``hardened()`` here supply everything else.
"""

from datetime import UTC, datetime, timedelta

INTUNE_APP = "0000000a-0000-0000-c000-000000000000"
DEFENDER_CONNECTOR = "fc780465-2017-40d4-a0c5-307022471b92"
SUB = "/subscriptions/sub1/providers"
FIREWALL_ID = (
    "/subscriptions/sub1/resourceGroups/hub/providers/Microsoft.Network/azureFirewalls/fw1"
)
POLICY_ID = (
    "/subscriptions/sub1/resourceGroups/hub/providers/Microsoft.Network/firewallPolicies/fp1"
)
GATEWAY_ID = (
    "/subscriptions/sub1/resourceGroups/web/providers/Microsoft.Network/applicationGateways/gw1"
)
WAF_ID = (
    "/subscriptions/sub1/resourceGroups/web/providers/Microsoft.Network/"
    "ApplicationGatewayWebApplicationFirewallPolicies/waf1"
)
WORKSPACE_ID = (
    "/subscriptions/sub1/resourceGroups/sec/providers/Microsoft.OperationalInsights/workspaces/ws1"
)
DIAGNOSTICS = "/providers/Microsoft.Insights/diagnosticSettings"
SENTINEL = f"{WORKSPACE_ID}/providers/Microsoft.SecurityInsights"


def _iso(days_ago: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")


def _values(*items):
    return {"value": list(items)}


OVERVIEW = {
    "enrolledDeviceCount": 15,
    "deviceOperatingSystemSummary": {"windowsCount": 10, "macOSCount": 2, "iOSCount": 3},
}


def _nsg(port: str, source: str = "Internet") -> dict:
    return {
        "name": "nsg-web",
        "properties": {
            "securityRules": [
                {
                    "name": "allow-in",
                    "properties": {
                        "direction": "Inbound",
                        "access": "Allow",
                        "sourceAddressPrefix": source,
                        "destinationPortRange": port,
                    },
                }
            ]
        },
    }


# --------------------------------------------------------------------------
# Weak
# --------------------------------------------------------------------------


def weak() -> dict:
    graph = {
        # Intune: devices enrolled, nothing assigned to protect them.
        "/deviceManagement/deviceCompliancePolicies": _values(),
        "/deviceManagement": {"settings": {"secureByDefault": False}},
        "/deviceManagement/managedDeviceOverview": OVERVIEW,
        "/deviceManagement/managedDevices": _values(
            {
                "deviceName": "PC1",
                "operatingSystem": "Windows",
                "complianceState": "compliant",
                "isEncrypted": True,
                "lastSyncDateTime": _iso(1),
            },
            {
                "deviceName": "PC2",
                "operatingSystem": "Windows",
                "complianceState": "noncompliant",
                "isEncrypted": False,
                "lastSyncDateTime": _iso(60),
            },
            {
                "deviceName": "IPHONE1",
                "operatingSystem": "iOS",
                "complianceState": "noncompliant",
                "jailBroken": "True",
                "lastSyncDateTime": _iso(2),
            },
            {
                "deviceName": "MAC1",
                "operatingSystem": "macOS",
                "complianceState": "compliant",
                "isEncrypted": True,
                "lastSyncDateTime": _iso(2),
            },
        ),
        "/deviceAppManagement/iosManagedAppProtections": _values(
            {"displayName": "iOS MAM", "isAssigned": True, "deviceComplianceRequired": False}
        ),
        "/deviceAppManagement/androidManagedAppProtections": _values(),
        "/deviceManagement/configurationPolicies": _values(),
        "/deviceManagement/deviceConfigurations": _values(),
        "/policies/mobileDeviceManagementPolicies": _values(
            {"id": INTUNE_APP, "appliesTo": "none"}
        ),
        "/deviceManagement/mobileThreatDefenseConnectors": _values(),
        "/deviceManagement/deviceEnrollmentConfigurations": _values(),
        # Defender
        "/security/secureScores": _values(
            {
                "currentScore": 30,
                "maxScore": 100,
                "averageComparativeScores": [{"basis": "TotalSeats", "averageScore": 45}],
            }
        ),
        "/security/incidents": _values(
            {
                "displayName": "Ransomware precursor",
                "severity": "high",
                "createdDateTime": _iso(12),
                "assignedTo": None,
            }
        ),
        "/security/identities/healthIssues": _values(
            {"displayName": "Sensor stopped communicating", "severity": "high"}
        ),
        "/security/identities/sensors": _values({"healthStatus": "notHealthyHigh"}),
        "/admin/sharepoint/settings": {
            "sharingCapability": "externalUserAndGuestSharing",
            "isResharingByExternalUsersEnabled": True,
            "isUnmanagedSyncAppForTenantRestricted": False,
        },
    }
    arm = {
        f"{SUB}/Microsoft.Network/networkSecurityGroups": [_nsg("3389")],
        f"{SUB}/Microsoft.Network/azureFirewalls": [
            {
                "id": FIREWALL_ID,
                "name": "fw1",
                "properties": {"firewallPolicy": {"id": POLICY_ID}, "sku": {"tier": "Standard"}},
            }
        ],
        f"{SUB}/Microsoft.Network/firewallPolicies": [
            {"id": POLICY_ID, "properties": {"threatIntelMode": "Alert"}}
        ],
        f"{SUB}/Microsoft.Network/applicationGateways": [
            {"id": GATEWAY_ID, "name": "gw1", "properties": {"firewallPolicy": {"id": WAF_ID}}}
        ],
        f"{SUB}/Microsoft.Network/ApplicationGatewayWebApplicationFirewallPolicies": [
            {
                "id": WAF_ID,
                "name": "waf1",
                "properties": {
                    "policySettings": {
                        "state": "Enabled",
                        "mode": "Detection",
                        "requestBodyCheck": False,
                    },
                    "managedRules": {"managedRuleSets": []},
                    "applicationGateways": [{"id": GATEWAY_ID}],
                },
            }
        ],
        f"{SUB}/Microsoft.Network/publicIPAddresses": [{"name": "pip1", "properties": {}}],
        f"{SUB}/Microsoft.Network/virtualNetworks": [{"name": "vnet1", "properties": {}}],
        f"{SUB}/Microsoft.Security/pricings": [
            {"name": "CloudPosture", "properties": {"pricingTier": "Free"}},
            {"name": "AI", "properties": {"pricingTier": "Free"}},
        ],
        f"{SUB}/Microsoft.CognitiveServices/accounts": [{"name": "aoai", "kind": "OpenAI"}],
        f"{SUB}/Microsoft.OperationalInsights/workspaces": [
            {"id": WORKSPACE_ID, "name": "ws1", "properties": {"retentionInDays": 30}}
        ],
        f"{SENTINEL}/onboardingStates": [{"name": "default"}],
        f"{SENTINEL}/dataConnectors": [{"kind": "AzureActivity"}],
        "/providers/microsoft.aadiam/diagnosticSettings": {"value": []},
    }
    purview = {
        "labels": [
            {"Name": n, "Disabled": False, "HasEncryption": False}
            for n in ("Public", "General", "Confidential")
        ],
        "label_policies": [],
        "auto_label_policies": [],
        "dlp_policies": [
            {
                "Name": "PII",
                "Enabled": True,
                "Mode": "TestWithNotifications",
                "ExchangeLocation": "All",
            }
        ],
        "dlp_rules": [
            {"Name": "r1", "Disabled": False, "BlockAccess": False},
            {"Name": "r2", "Disabled": False, "BlockAccess": False},
        ],
        "retention_policies": [],
        "communication_policies": [],
        "insider_risk_policies": [],
        "audit_config": {"UnifiedAuditLogIngestionEnabled": False},
        "unavailable": [{"area": "auto_label_policies"}, {"area": "insider_risk_policies"}],
        "errors": [],
    }
    exchange = {
        "atp_policy": {"EnableATPForSPOTeamsODB": False},
        "safe_links_policies": [],
        "safe_links_rules": [],
        "safe_attachment_policies": [],
        "safe_attachment_rules": [],
        "preset_policy_rules": [],
        "anti_phish_policies": [
            {
                "Name": "Office365 AntiPhish Default",
                "IsDefault": True,
                "Enabled": True,
                "EnableSpoofIntelligence": False,
            }
        ],
        "outbound_spam_policies": [{"Name": "Default", "AutoForwardingMode": "On"}],
        "dkim_configs": [{"Domain": "contoso.com", "Enabled": False}],
        "accepted_domains": [
            {"DomainName": "contoso.com", "DomainType": "Authoritative"},
            {"DomainName": "contoso.onmicrosoft.com", "DomainType": "Authoritative"},
        ],
        "transport_config": {"SmtpClientAuthenticationDisabled": False},
        "organization_config": {"AuditDisabled": True, "OAuth2ClientProfileEnabled": True},
        "external_in_outlook": [{"Enabled": False}],
        "irm_config": {"AzureRMSLicensingEnabled": False, "InternalLicensingEnabled": False},
        "unavailable": [],
        "errors": [],
    }
    return {
        "graph": graph,
        "arm": arm,
        "sidecar": {"collect_purview.ps1": purview, "collect_exo_security.ps1": exchange},
        "dns": {},
    }


# --------------------------------------------------------------------------
# Hardened
# --------------------------------------------------------------------------


def _catalog(family: str, platform: str = "windows10", title: str = "") -> dict:
    return {
        "name": title or family,
        "platforms": platform,
        "isAssigned": True,
        "templateReference": {"templateFamily": family, "templateDisplayName": title},
    }


def hardened() -> dict:
    assigned = {"assignments": [{"id": "a"}]}
    graph = {
        "/deviceManagement/deviceCompliancePolicies": _values(
            {
                "@odata.type": "#microsoft.graph.windows10CompliancePolicy",
                "displayName": "Win",
                "bitLockerEnabled": True,
                **assigned,
            },
            {
                "@odata.type": "#microsoft.graph.macOSCompliancePolicy",
                "displayName": "Mac",
                **assigned,
            },
            {
                "@odata.type": "#microsoft.graph.iosCompliancePolicy",
                "displayName": "iOS",
                **assigned,
            },
        ),
        "/deviceManagement": {"settings": {"secureByDefault": True}},
        "/deviceManagement/managedDeviceOverview": OVERVIEW,
        "/deviceManagement/managedDevices": _values(
            *(
                {
                    "deviceName": f"PC{i}",
                    "operatingSystem": "Windows",
                    "complianceState": "compliant",
                    "isEncrypted": True,
                    "lastSyncDateTime": _iso(1),
                }
                for i in range(10)
            )
        ),
        "/deviceAppManagement/iosManagedAppProtections": _values(
            {"displayName": "iOS MAM", "isAssigned": True, "deviceComplianceRequired": True}
        ),
        "/deviceAppManagement/androidManagedAppProtections": _values(
            {"displayName": "Android MAM", "isAssigned": True, "deviceComplianceRequired": True}
        ),
        "/deviceManagement/configurationPolicies": _values(
            _catalog("endpointSecurityDiskEncryption", title="BitLocker"),
            _catalog("endpointSecurityFirewall"),
            _catalog("endpointSecurityAntivirus"),
            _catalog("endpointSecurityAttackSurfaceReduction"),
            _catalog("endpointSecurityEndpointDetectionAndResponse"),
            _catalog("endpointSecurityApplicationControl"),
            _catalog("baseline", title="Security Baseline for Windows 10 and later"),
            _catalog(
                "endpointSecurityAccountProtection",
                title="Local admin password solution (Windows LAPS)",
            ),
            _catalog("endpointSecurityAccountProtection", title="Windows Hello for Business"),
            _catalog("endpointSecurityDiskEncryption", platform="macOS", title="FileVault"),
            _catalog("endpointSecurityFirewall", platform="macOS"),
        ),
        "/deviceManagement/deviceConfigurations": _values(
            {"@odata.type": "#microsoft.graph.windowsUpdateForBusinessConfiguration", **assigned},
            {"@odata.type": "#microsoft.graph.macOSSoftwareUpdateConfiguration", **assigned},
            {"@odata.type": "#microsoft.graph.iosUpdateConfiguration", **assigned},
        ),
        "/policies/mobileDeviceManagementPolicies": _values({"id": INTUNE_APP, "appliesTo": "all"}),
        "/deviceManagement/mobileThreatDefenseConnectors": _values(
            {
                "id": DEFENDER_CONNECTOR,
                "partnerState": "enabled",
                "androidEnabled": True,
                "iosEnabled": True,
            }
        ),
        "/deviceManagement/deviceEnrollmentConfigurations": _values(),
        "/security/secureScores": _values(
            {
                "currentScore": 78,
                "maxScore": 100,
                "averageComparativeScores": [{"basis": "TotalSeats", "averageScore": 45}],
            }
        ),
        "/security/incidents": _values(),
        "/security/identities/healthIssues": _values(),
        "/security/identities/sensors": _values({"healthStatus": "healthy"}),
        "/admin/sharepoint/settings": {
            "sharingCapability": "existingExternalUserSharingOnly",
            "isResharingByExternalUsersEnabled": False,
            "isUnmanagedSyncAppForTenantRestricted": True,
        },
    }
    arm = {
        f"{SUB}/Microsoft.Network/networkSecurityGroups": [_nsg("443")],
        f"{SUB}/Microsoft.Network/azureFirewalls": [
            {
                "id": FIREWALL_ID,
                "name": "fw1",
                "properties": {"firewallPolicy": {"id": POLICY_ID}, "sku": {"tier": "Premium"}},
            }
        ],
        f"{SUB}/Microsoft.Network/firewallPolicies": [
            {
                "id": POLICY_ID,
                "properties": {
                    "threatIntelMode": "Deny",
                    "intrusionDetection": {"mode": "Deny"},
                    "transportSecurity": {"certificateAuthority": {"name": "ca"}},
                },
            }
        ],
        f"{SUB}/Microsoft.Network/applicationGateways": [
            {"id": GATEWAY_ID, "name": "gw1", "properties": {"firewallPolicy": {"id": WAF_ID}}}
        ],
        f"{SUB}/Microsoft.Network/ApplicationGatewayWebApplicationFirewallPolicies": [
            {
                "id": WAF_ID,
                "name": "waf1",
                "properties": {
                    "policySettings": {
                        "state": "Enabled",
                        "mode": "Prevention",
                        "requestBodyCheck": True,
                    },
                    "managedRules": {
                        "managedRuleSets": [
                            {"ruleSetType": "Microsoft_DefaultRuleSet"},
                            {"ruleSetType": "Microsoft_BotManagerRuleSet"},
                        ]
                    },
                    "applicationGateways": [{"id": GATEWAY_ID}],
                },
            }
        ],
        f"{SUB}/Microsoft.Network/publicIPAddresses": [{"name": "pip1", "properties": {}}],
        f"{SUB}/Microsoft.Network/virtualNetworks": [
            {"name": "vnet1", "properties": {"enableDdosProtection": True}}
        ],
        f"{SUB}/Microsoft.Network/routeTables": [
            {
                "name": "rt",
                "properties": {
                    "routes": [
                        {
                            "properties": {
                                "addressPrefix": "0.0.0.0/0",
                                "nextHopType": "VirtualAppliance",
                            }
                        }
                    ]
                },
            }
        ],
        f"{FIREWALL_ID}{DIAGNOSTICS}": [{"name": "to-law"}],
        f"{GATEWAY_ID}{DIAGNOSTICS}": [{"name": "to-law"}],
        f"{SUB}/Microsoft.Security/pricings": [
            {"name": "CloudPosture", "properties": {"pricingTier": "Standard"}},
            {"name": "AI", "properties": {"pricingTier": "Standard"}},
            {"name": "VirtualMachines", "properties": {"pricingTier": "Standard"}},
        ],
        f"{SUB}/Microsoft.CognitiveServices/accounts": [{"name": "aoai", "kind": "OpenAI"}],
        f"{SUB}/Microsoft.OperationalInsights/workspaces": [
            {"id": WORKSPACE_ID, "name": "ws1", "properties": {"retentionInDays": 365}}
        ],
        f"{SENTINEL}/onboardingStates": [{"name": "default"}],
        f"{SENTINEL}/dataConnectors": [
            {"kind": "AzureActiveDirectory"},
            {"kind": "MicrosoftThreatProtection"},
        ],
        "/providers/microsoft.aadiam/diagnosticSettings": {
            "value": [
                {
                    "properties": {
                        "workspaceId": WORKSPACE_ID,
                        "logs": [
                            {"category": "SignInLogs", "enabled": True},
                            {"category": "AuditLogs", "enabled": True},
                        ],
                    }
                }
            ]
        },
    }
    purview = {
        "labels": [
            {"Name": "Public", "Disabled": False, "HasEncryption": False},
            {"Name": "Confidential", "Disabled": False, "HasEncryption": True},
        ],
        "label_policies": [
            {
                "Name": "Global",
                "Enabled": True,
                "Labels": ["Public", "Confidential"],
                "Settings": [
                    "[mandatory, true]",
                    "[defaultlabelid, 1234]",
                    "[requiredowngradejustification, true]",
                ],
            }
        ],
        "auto_label_policies": [
            {"Name": "PII", "Enabled": True, "Mode": "Enable", "SharePointLocation": "All"}
        ],
        "dlp_policies": [
            {"Name": "PII", "Enabled": True, "Mode": "Enable", "ExchangeLocation": "All"}
        ],
        "dlp_rules": [{"Name": "r1", "Disabled": False, "BlockAccess": True}],
        "retention_policies": [{"Name": "Mail 7y", "Enabled": True, "ExchangeLocation": "All"}],
        "communication_policies": [{"Name": "Copilot", "Enabled": True}],
        "insider_risk_policies": [{"Name": "Risky AI usage", "Enabled": True}],
        "audit_config": {"UnifiedAuditLogIngestionEnabled": True},
        "unavailable": [],
        "errors": [],
    }
    exchange = {
        "atp_policy": {"EnableATPForSPOTeamsODB": True, "EnableSafeDocs": True},
        "safe_links_policies": [],
        "safe_links_rules": [],
        "safe_attachment_policies": [],
        "safe_attachment_rules": [],
        "preset_policy_rules": [
            {"Identity": "Standard Preset Security Policy", "State": "Enabled"}
        ],
        "anti_phish_policies": [
            {
                "Name": "Office365 AntiPhish Default",
                "IsDefault": True,
                "Enabled": True,
                "EnableSpoofIntelligence": True,
                "HonorDmarcPolicy": True,
            }
        ],
        "outbound_spam_policies": [{"Name": "Default", "AutoForwardingMode": "Off"}],
        "dkim_configs": [{"Domain": "contoso.com", "Enabled": True}],
        "accepted_domains": [{"DomainName": "contoso.com", "DomainType": "Authoritative"}],
        "transport_config": {"SmtpClientAuthenticationDisabled": True},
        "organization_config": {"AuditDisabled": False, "OAuth2ClientProfileEnabled": True},
        "external_in_outlook": [{"Enabled": True}],
        "irm_config": {"AzureRMSLicensingEnabled": True, "InternalLicensingEnabled": True},
        "unavailable": [],
        "errors": [],
    }
    return {
        "graph": graph,
        "arm": arm,
        "sidecar": {"collect_purview.ps1": purview, "collect_exo_security.ps1": exchange},
        "dns": {
            "contoso.com": ["v=spf1 include:spf.protection.outlook.com -all"],
            "_dmarc.contoso.com": ["v=DMARC1; p=reject; rua=mailto:dmarc@contoso.com"],
        },
    }
