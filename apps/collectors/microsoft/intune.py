"""Intune collectors — the Zero Trust Devices pillar.

Read-only throughout (DeviceManagement*.Read.All). Every capability flag here
counts only ASSIGNED policy: a policy nobody is targeted by protects no device,
and the authored-but-unassigned trap is as common in Intune as it is with
sensitivity labels.

Settings catalog and endpoint security policies exist only on the Graph beta
endpoint. That is where every modern tenant configures BitLocker, firewall,
ASR and LAPS, so reading v1.0 alone would report a well-run tenant as bare.
Beta is used for those reads and nothing else.
"""

from collections import Counter
from datetime import UTC, datetime, timedelta

from apps.collectors.base import UnauthorisedError
from apps.collectors.registry import register_collector

from .base import GraphCollector


def _parse(dt: str | None):
    if not dt:
        return None
    try:
        return datetime.fromisoformat(dt.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def _odata_type(item: dict) -> str:
    return str(item.get("@odata.type", "")).rsplit(".", 1)[-1]


def _device_counts(client) -> dict:
    """Managed devices per platform, so a platform with no devices is not a gap."""
    overview = client.get("/deviceManagement/managedDeviceOverview")
    summary = overview.get("deviceOperatingSystemSummary") or {}
    return {
        "windows_device_count": summary.get("windowsCount", 0) or 0,
        "macos_device_count": summary.get("macOSCount", 0) or 0,
        "ios_device_count": summary.get("iOSCount", 0) or 0,
        "android_device_count": (
            (summary.get("androidCount", 0) or 0)
            + (summary.get("androidFullyManagedCount", 0) or 0)
            + (summary.get("androidWorkProfileCount", 0) or 0)
            + (summary.get("androidCorporateWorkProfileCount", 0) or 0)
            + (summary.get("androidDedicatedCount", 0) or 0)
        ),
        "enrolled_device_count": overview.get("enrolledDeviceCount", 0) or 0,
    }


# --------------------------------------------------------------------------
# Compliance
# --------------------------------------------------------------------------


@register_collector
class IntuneComplianceCollector(GraphCollector):
    key = "intune.compliance"
    display_name = "Intune device compliance policies"
    endpoint = "/deviceManagement/deviceCompliancePolicies"
    required_scopes = ["DeviceManagementConfiguration.Read.All"]
    answers = ["END-001"]
    is_optional = True  # Requires Intune.

    PLATFORMS = {
        "windows10CompliancePolicy": "windows",
        "macOSCompliancePolicy": "macos",
        "iosCompliancePolicy": "ios",
        "androidDeviceOwnerCompliancePolicy": "android",
        "androidWorkProfileCompliancePolicy": "android",
        "androidCompliancePolicy": "android",
        "aospDeviceOwnerCompliancePolicy": "android",
    }

    def collect(self, client, tenant):
        policies = list(
            client.list(
                "/deviceManagement/deviceCompliancePolicies", params={"$expand": "assignments"}
            )
        )
        settings = (
            client.get("/deviceManagement", params={"$select": "settings"}).get("settings") or {}
        )
        counts = _device_counts(client)

        covered: set[str] = set()
        unassigned, entries = 0, []
        windows_requires_bitlocker = False
        for policy in policies:
            platform = self.PLATFORMS.get(_odata_type(policy), "other")
            assigned = bool(policy.get("assignments"))
            unassigned += not assigned
            entries.append(
                {"name": policy.get("displayName"), "platform": platform, "assigned": assigned}
            )
            if not assigned:
                continue
            covered.add(platform)
            if platform == "windows" and policy.get("bitLockerEnabled"):
                windows_requires_bitlocker = True

        in_use = [
            platform
            for platform in ("windows", "macos", "ios", "android")
            if counts[f"{platform}_device_count"] > 0
        ]
        return {
            "policy_count": len(policies),
            "unassigned_policy_count": unassigned,
            "platforms_in_use": in_use,
            "platforms_with_policy": sorted(covered),
            # The headline: a platform carrying devices with no definition of
            # what a healthy one looks like.
            "platforms_without_policy": [p for p in in_use if p not in covered],
            "platforms_without_policy_count": len([p for p in in_use if p not in covered]),
            # Off means a device with no assigned policy reports as compliant —
            # and passes every Conditional Access compliance check.
            "secure_by_default": bool(settings.get("secureByDefault")),
            "windows_requires_bitlocker": windows_requires_bitlocker,
            **counts,
            "policies": entries,
        }


@register_collector
class IntuneManagedDevicesCollector(GraphCollector):
    key = "intune.devices"
    display_name = "Intune managed device state"
    endpoint = "/deviceManagement/managedDevices"
    required_scopes = ["DeviceManagementManagedDevices.Read.All"]
    answers = ["END-001", "END-003", "OPS-012"]
    is_optional = True

    def collect(self, client, tenant):
        stale_cutoff = datetime.now(UTC) - timedelta(days=30)
        total = compliant = noncompliant = stale = jailbroken = 0
        unencrypted, os_counter, owner_counter = 0, Counter(), Counter()
        jailbroken_devices, unencrypted_devices = [], []

        for device in client.list(
            "/deviceManagement/managedDevices",
            params={
                "$select": (
                    "deviceName,operatingSystem,complianceState,isEncrypted,"
                    "lastSyncDateTime,managedDeviceOwnerType,jailBroken"
                )
            },
            max_pages=50,
        ):
            total += 1
            os_name = device.get("operatingSystem") or "unknown"
            os_counter[os_name] += 1
            owner_counter[device.get("managedDeviceOwnerType") or "unknown"] += 1
            state = device.get("complianceState")
            compliant += state == "compliant"
            noncompliant += state == "noncompliant"
            last = _parse(device.get("lastSyncDateTime"))
            stale += last is not None and last < stale_cutoff
            if str(device.get("jailBroken")).lower() == "true":
                jailbroken += 1
                jailbroken_devices.append(device.get("deviceName"))
            # Encryption is meaningful for desktops; mobile OSes encrypt natively.
            if os_name.lower() in ("windows", "macos") and device.get("isEncrypted") is False:
                unencrypted += 1
                unencrypted_devices.append(device.get("deviceName"))

        return {
            "device_count": total,
            "compliant_count": compliant,
            "noncompliant_count": noncompliant,
            "compliance_pct": round(compliant / total * 100, 1) if total else 0.0,
            "stale_30_days": stale,
            "jailbroken_count": jailbroken,
            "jailbroken_devices": sorted(filter(None, jailbroken_devices))[:50],
            "unencrypted_desktop_count": unencrypted,
            "unencrypted_desktops": sorted(filter(None, unencrypted_devices))[:50],
            "by_operating_system": [{"os": o, "count": n} for o, n in os_counter.most_common()],
            "by_ownership": dict(owner_counter),
        }


# --------------------------------------------------------------------------
# App protection (MAM)
# --------------------------------------------------------------------------


@register_collector
class IntuneAppProtectionCollector(GraphCollector):
    """Data protection inside apps, which works on unenrolled personal devices."""

    key = "intune.app_protection"
    display_name = "Intune app protection policies"
    endpoint = "/deviceAppManagement/{ios,android}ManagedAppProtections"
    required_scopes = ["DeviceManagementApps.Read.All"]
    answers = ["END-008"]
    is_optional = True

    def collect(self, client, tenant):
        result: dict = {}
        for platform in ("ios", "android"):
            policies = list(
                client.list(
                    f"/deviceAppManagement/{platform}ManagedAppProtections",
                    params={"$expand": "assignments"},
                )
            )
            assigned = [p for p in policies if p.get("isAssigned") or p.get("assignments")]
            result.update(
                {
                    f"{platform}_policy_count": len(policies),
                    f"{platform}_assigned": bool(assigned),
                    # deviceComplianceRequired blocks jailbroken and rooted
                    # devices from opening managed apps.
                    f"{platform}_blocks_compromised": any(
                        p.get("deviceComplianceRequired") for p in assigned
                    ),
                    f"{platform}_requires_pin": any(p.get("pinRequired") for p in assigned),
                    f"{platform}_blocks_backup": any(p.get("dataBackupBlocked") for p in assigned),
                    f"{platform}_policies": [
                        {"name": p.get("displayName"), "assigned": p in assigned} for p in policies
                    ],
                }
            )
        return result


# --------------------------------------------------------------------------
# Endpoint security and configuration
# --------------------------------------------------------------------------


@register_collector
class IntuneEndpointSecurityCollector(GraphCollector):
    """Which protections are actually pushed to devices.

    Reads both surfaces: settings catalog / endpoint security policies (beta,
    where current tenants configure everything) and the older v1.0 device
    configuration templates (where long-established tenants still do).
    """

    key = "intune.endpoint_security"
    display_name = "Intune endpoint security and configuration"
    endpoint = "/deviceManagement/configurationPolicies (beta), /deviceConfigurations"
    required_scopes = ["DeviceManagementConfiguration.Read.All"]
    answers = ["END-003", "END-004", "END-005", "END-006", "END-007"]
    is_optional = True

    #: Endpoint security template families, by the capability they deliver.
    FAMILIES = {
        "endpointSecurityDiskEncryption": "disk_encryption",
        "endpointSecurityFirewall": "firewall",
        "endpointSecurityAntivirus": "antivirus",
        "endpointSecurityAttackSurfaceReduction": "asr",
        "endpointSecurityEndpointDetectionAndResponse": "edr",
        "endpointSecurityApplicationControl": "app_control",
        "endpointSecurityEndpointPrivilegeManagement": "epm",
        "baseline": "security_baseline",
    }

    def collect(self, client, tenant):
        found: set[str] = set()

        policies = list(
            client.list(
                "/deviceManagement/configurationPolicies",
                params={"$select": "id,name,platforms,technologies,templateReference,isAssigned"},
                beta=True,
            )
        )
        assigned_catalog = 0
        for policy in policies:
            if not policy.get("isAssigned"):
                continue
            assigned_catalog += 1
            platform = self._platform(policy.get("platforms"))
            template = policy.get("templateReference") or {}
            family = template.get("templateFamily") or ""
            title = f"{template.get('templateDisplayName') or ''} {policy.get('name') or ''}"
            title = title.lower()
            capability = self.FAMILIES.get(family)
            if capability:
                found.add(f"{platform}_{capability}")
            if family == "endpointSecurityAccountProtection" or "laps" in title:
                if "laps" in title or "local admin password" in title:
                    found.add(f"{platform}_laps")
                if "hello" in title:
                    found.add(f"{platform}_whfb")
            if family == "endpointSecurityDiskEncryption":
                found.add(f"{platform}_disk_encryption")

        legacy = list(
            client.list("/deviceManagement/deviceConfigurations", params={"$expand": "assignments"})
        )
        assigned_legacy = 0
        for config in legacy:
            if not config.get("assignments"):
                continue
            assigned_legacy += 1
            found |= self._legacy_capabilities(config)

        counts = _device_counts(client)

        def has(name):
            return name in found

        return {
            "settings_catalog_policy_count": len(policies),
            "assigned_settings_catalog_count": assigned_catalog,
            "device_configuration_count": len(legacy),
            "assigned_device_configuration_count": assigned_legacy,
            "windows_bitlocker": has("windows_disk_encryption"),
            "windows_firewall": has("windows_firewall"),
            "windows_antivirus": has("windows_antivirus"),
            "windows_asr": has("windows_asr"),
            "windows_edr": has("windows_edr"),
            "windows_laps": has("windows_laps"),
            "windows_whfb": has("windows_whfb"),
            "windows_app_control": has("windows_app_control"),
            "windows_epm": has("windows_epm"),
            "windows_update_policy": has("windows_update"),
            "windows_security_baseline": has("windows_security_baseline"),
            "macos_filevault": has("macos_disk_encryption"),
            "macos_firewall": has("macos_firewall"),
            "macos_antivirus": has("macos_antivirus"),
            "macos_update_policy": has("macos_update"),
            "ios_update_policy": has("ios_update"),
            "capabilities": sorted(found),
            **counts,
        }

    @staticmethod
    def _platform(platforms) -> str:
        text = str(platforms or "").lower()
        if "macos" in text:
            return "macos"
        if "ios" in text:
            return "ios"
        if "android" in text:
            return "android"
        return "windows"

    @staticmethod
    def _legacy_capabilities(config: dict) -> set[str]:
        kind = _odata_type(config)
        found: set[str] = set()
        if kind == "windows10EndpointProtectionConfiguration":
            if config.get("bitLockerEncryptDevice"):
                found.add("windows_disk_encryption")
            profiles = [
                config.get(f"firewallProfile{p}") or {} for p in ("Domain", "Private", "Public")
            ]
            if any(profile.get("firewallEnabled") == "allowed" for profile in profiles):
                found.add("windows_firewall")
            if any(
                str(value) in ("block", "auditMode", "warn")
                for key, value in config.items()
                if key.startswith("defenderAttackSurface")
                or key.startswith("defenderOffice")
                or key.startswith("defenderScript")
            ):
                found.add("windows_asr")
        elif kind == "windowsUpdateForBusinessConfiguration":
            found.add("windows_update")
        elif kind == "windowsIdentityProtectionConfiguration":
            if config.get("windowsHelloForBusinessBlocked") is False:
                found.add("windows_whfb")
        elif kind == "windowsDefenderAdvancedThreatProtectionConfiguration":
            found.add("windows_edr")
        elif kind == "macOSEndpointProtectionConfiguration":
            if config.get("fileVaultEnabled"):
                found.add("macos_disk_encryption")
            if config.get("firewallEnabled"):
                found.add("macos_firewall")
        elif kind == "macOSSoftwareUpdateConfiguration":
            found.add("macos_update")
        elif kind == "iosUpdateConfiguration":
            found.add("ios_update")
        return found


# --------------------------------------------------------------------------
# Tenant-level device management settings
# --------------------------------------------------------------------------


@register_collector
class IntuneTenantSettingsCollector(GraphCollector):
    key = "intune.tenant_settings"
    display_name = "Intune enrolment and Defender connection"
    endpoint = "/policies/mobileDeviceManagementPolicies (beta), /mobileThreatDefenseConnectors"
    required_scopes = ["Policy.Read.All", "DeviceManagementServiceConfig.Read.All"]
    answers = ["END-004", "END-009"]
    is_optional = True

    INTUNE_APP_ID = "0000000a-0000-0000-c000-000000000000"
    DEFENDER_CONNECTOR_ID = "fc780465-2017-40d4-a0c5-307022471b92"

    def collect(self, client, tenant):
        mdm_scope = "unknown"
        try:
            for policy in client.list("/policies/mobileDeviceManagementPolicies", beta=True):
                if policy.get("id") == self.INTUNE_APP_ID:
                    # "all", "selected" or "none": whether Entra join enrols
                    # the device in Intune automatically.
                    mdm_scope = policy.get("appliesTo") or "none"
        except UnauthorisedError as exc:
            # Graph does not serve this setting to app-only callers at all
            # ("Unsupported app-only call"). That is one unreadable value, not
            # a reason to lose the connector and restrictions below; "unknown"
            # sends the enrolment control to a consultant instead.
            if "app-only" not in str(exc).lower():
                raise

        connector = next(
            (
                c
                for c in client.list("/deviceManagement/mobileThreatDefenseConnectors")
                if c.get("id") == self.DEFENDER_CONNECTOR_ID
            ),
            {},
        )
        restrictions = [
            c
            for c in client.list("/deviceManagement/deviceEnrollmentConfigurations")
            if _odata_type(c) == "deviceEnrollmentPlatformRestrictionsConfiguration"
        ]
        default = next((r for r in restrictions if r.get("priority") == 0), {})
        windows = default.get("windowsRestriction") or {}

        return {
            "mdm_user_scope": mdm_scope,
            "defender_connector_state": connector.get("partnerState") or "notConfigured",
            "defender_connector_enabled": connector.get("partnerState") == "enabled",
            "defender_android_enabled": bool(connector.get("androidEnabled")),
            "defender_ios_enabled": bool(connector.get("iosEnabled")),
            "windows_personal_enrolment_blocked": bool(
                windows.get("personalDeviceEnrollmentBlocked")
            ),
            "enrolment_restriction_count": len(restrictions),
        }
