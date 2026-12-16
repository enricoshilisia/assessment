"""Canonical Azure Landing Zone shapes. BUILD_PLAN §7.1."""

#: The ALZ archetype: an intermediate root beneath Tenant Root, then Platform
#: (containing Management, Connectivity and Identity), Landing Zones (containing
#: Corp and Online), Sandbox and Decommissioned.
ALZ_ARCHETYPE = {
    "platform": ["management", "connectivity", "identity"],
    "landingzones": ["corp", "online"],
    "sandbox": [],
    "decommissioned": [],
}

#: Name fragments that identify an archetype slot. Most customers rename the
#: intermediate root to their company name, so matching is on the CHILDREN, not
#: on the root — this is why the detector scores structurally rather than by
#: string equality (§7.1 Stage 1).
SLOT_KEYWORDS = {
    "platform": {"platform", "plat"},
    "management": {"management", "mgmt", "mgt"},
    "connectivity": {"connectivity", "connect", "network", "hub"},
    "identity": {"identity", "ident", "idam"},
    "landingzones": {"landingzones", "landing-zones", "landingzone", "lz", "workloads"},
    "corp": {"corp", "corporate", "internal"},
    "online": {"online", "external", "public"},
    "sandbox": {"sandbox", "sbx", "dev-test", "sandpit"},
    "decommissioned": {"decommissioned", "decom", "retired"},
}

#: ALZ policy assignments expected at the platform scopes. The real diff is
#: fetched from the published ALZ library at run time (§16 — "fetch the library
#: at run time with a cached fallback"); this list is the offline fallback.
ALZ_CORE_ASSIGNMENTS = [
    "Deny-Public-IP",
    "Deny-RDP-From-Internet",
    "Deny-Subnet-Without-Nsg",
    "Deploy-ASC-Monitoring",
    "Deploy-Diagnostics-LogAnalytics",
    "Deploy-VM-Backup",
    "Enforce-Encryption-CMK",
    "Deny-Storage-http",
    "Deploy-Private-DNS-Zones",
    "Enable-DDoS-VNET",
    "Audit-PeDnsZones",
]

#: Signatures distinguishing the deployment path (§7.1 Stage 4). A Terraform
#: estate must be remediated through the pipeline, not the portal — advice that
#: ignores this is worse than no advice, because portal changes get reverted on
#: the next apply.
DEPLOYMENT_SIGNATURES = {
    "terraform": ["caf-enterprise-scale", "terraform", "tfstate", "avm-ptn-alz"],
    "bicep": ["alz-bicep", "bicep", "arm-ttk", "deploy-alz"],
    "portal": ["portal-accelerator", "enterprisescale"],
}
