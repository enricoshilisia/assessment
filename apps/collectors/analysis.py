"""Observations drawn straight from collected evidence.

This is NOT scoring. Scoring belongs to a framework — versioned content, with
weights, a jurisdiction overlay, provenance and human review (BUILD_PLAN §8).
This module answers a narrower question a consultant needs the moment a run
finishes and long before a framework has been chosen: *what does this tenant
actually look like?*

Every observation names the collector it came from, so anything shown here can
be traced back to an API response at a known timestamp. Thresholds are
deliberately conservative and are for orientation, not for a client deliverable.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from apps.core.models import Severity

# Groups, in the order a consultant reads them.
GROUPS = [
    ("identity", "Identity and access"),
    ("compliance", "Purview and compliance"),
    ("data", "Data and residency"),
    ("governance", "Cloud governance"),
    ("estate", "Estate and licensing"),
    ("cost", "Cost"),
]


@dataclass
class Observation:
    key: str
    group: str
    label: str
    value: str
    severity: str = Severity.INFO
    note: str = ""
    collector: str = ""
    detail: list[str] = field(default_factory=list)


@dataclass
class Rule:
    key: str
    group: str
    label: str
    collector: str
    #: Receives the collector payload, returns an Observation or None.
    evaluate: Callable[[dict], Observation | None]


def _get(payload: dict, key: str, default=None):
    value = payload.get(key, default)
    return default if value is None else value


def _pct(part, whole) -> float:
    try:
        return round(float(part) / float(whole) * 100, 1) if whole else 0.0
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


# --------------------------------------------------------------------------
# Identity
# --------------------------------------------------------------------------


def _mfa_coverage(p):
    total = _get(p, "total_users", 0)
    if not total:
        return None
    coverage = _get(p, "coverage_pct", 0)
    if coverage < 50:
        sev, note = Severity.CRITICAL, "Most accounts can be reached with a password alone."
    elif coverage < 80:
        sev, note = Severity.HIGH, "A substantial population remains unenrolled."
    elif coverage < 95:
        sev, note = Severity.MEDIUM, "A small population remains unenrolled."
    else:
        sev, note = Severity.INFO, "Broad coverage."
    return Observation(
        key="mfa_coverage",
        group="identity",
        label="MFA coverage",
        value=f"{coverage}%",
        severity=sev,
        note=f"{_get(p, 'mfa_capable', 0)} of {total} users registered. {note}",
    )


def _admins_without_mfa(p):
    missing = _get(p, "admins_without_mfa", 0)
    admins = _get(p, "admin_count", 0)
    if not admins:
        return None
    return Observation(
        key="admins_without_mfa",
        group="identity",
        label="Administrators without MFA",
        value=str(missing),
        severity=Severity.CRITICAL if missing else Severity.INFO,
        note=(
            f"{missing} of {admins} privileged accounts are not registered for MFA."
            if missing
            else f"All {admins} privileged accounts are registered."
        ),
    )


def _phishing_resistant(p):
    pct = _get(p, "phishing_resistant_pct", 0)
    if not _get(p, "total_users", 0):
        return None
    return Observation(
        key="phishing_resistant",
        group="identity",
        label="Phishing-resistant methods",
        value=f"{pct}%",
        severity=Severity.MEDIUM if pct < 10 else Severity.INFO,
        note=(
            "SMS and voice do not survive an adversary-in-the-middle attack; "
            "FIDO2, Windows Hello and certificates do."
        ),
    )


def _conditional_access(p):
    total = _get(p, "policy_count", 0)
    enabled = _get(p, "enabled_count", 0)
    report_only = _get(p, "report_only_count", 0)

    if total == 0:
        return Observation(
            key="conditional_access",
            group="identity",
            label="Conditional Access",
            value="None",
            severity=Severity.CRITICAL,
            note="No Conditional Access policies exist in this tenant.",
        )
    if enabled == 0:
        return Observation(
            key="conditional_access",
            group="identity",
            label="Conditional Access",
            value=f"0 of {total} enforced",
            severity=Severity.HIGH,
            note=f"All {report_only} policies are report-only. Nothing is enforced.",
        )
    return Observation(
        key="conditional_access",
        group="identity",
        label="Conditional Access",
        value=f"{enabled} enforced",
        severity=Severity.MEDIUM if not _get(p, "requires_mfa_all_users") else Severity.INFO,
        note=(
            f"{report_only} report-only. "
            + (
                "No enforced policy requires MFA across all users and all apps."
                if not _get(p, "requires_mfa_all_users")
                else "MFA required across all users and applications."
            )
        ),
    )


def _legacy_auth(p):
    if not _get(p, "policy_count", 0):
        return None
    blocked = bool(_get(p, "blocks_legacy_auth"))
    return Observation(
        key="legacy_auth",
        group="identity",
        label="Legacy authentication",
        value="Blocked" if blocked else "Not blocked",
        severity=Severity.INFO if blocked else Severity.HIGH,
        note=(
            ""
            if blocked
            else "Legacy protocols bypass MFA entirely, whatever the coverage figure says."
        ),
    )


def _global_admins(p):
    count = _get(p, "global_admin_count", 0)
    if count > 8:
        sev, note = Severity.HIGH, "Well above the commonly recommended maximum of five."
    elif count > 5:
        sev, note = Severity.MEDIUM, "Above the commonly recommended maximum of five."
    elif count < 2:
        sev, note = (
            Severity.MEDIUM,
            "Too few to recover from a lockout without a break-glass account.",
        )
    else:
        sev, note = Severity.INFO, ""
    return Observation(
        key="global_admins",
        group="identity",
        label="Global Administrators",
        value=str(count),
        severity=sev,
        note=note,
    )


def _guests(p):
    guests = _get(p, "guest_count", 0)
    if not guests:
        return None
    stale = _get(p, "never_signed_in", 0)
    return Observation(
        key="guests",
        group="identity",
        label="Guest accounts",
        value=str(guests),
        severity=Severity.MEDIUM if _pct(stale, guests) > 50 else Severity.INFO,
        note=(
            f"{stale} have never signed in, across "
            f"{_get(p, 'distinct_origin_domains', 0)} external domains."
        ),
    )


def _admin_geography(p):
    examined = _get(p, "sign_ins_examined", 0)
    if not examined:
        return None
    foreign_pct = _get(p, "foreign_sign_in_pct", 0)
    countries = [c.get("country") for c in _get(p, "countries", []) if c.get("country")]
    sampled = _get(p, "privileged_users_sampled", 0)
    total = _get(p, "privileged_users", 0)
    return Observation(
        key="admin_geography",
        group="identity",
        label="Administrator sign-in locations",
        value=", ".join(countries[:5]) or "unknown",
        severity=Severity.MEDIUM if foreign_pct > 20 else Severity.INFO,
        note=(
            f"{foreign_pct}% of examined sign-ins originated outside "
            f"{_get(p, 'home_country', 'the home country')}. "
            + (
                f"Sample of {sampled} of {total} privileged accounts."
                if _get(p, "is_sample")
                else f"All {total} privileged accounts examined."
            )
        ),
    )


# --------------------------------------------------------------------------
# Entra security configuration
# --------------------------------------------------------------------------


def _auth_methods(p):
    enabled = _get(p, "enabled_count", 0)
    if not _get(p, "method_count", 0):
        return None
    strong = _get(p, "has_phishing_resistant_option")
    weak = _get(p, "weak_methods_enabled", 0)
    return Observation(
        key="auth_methods",
        group="identity",
        label="Authentication methods permitted",
        value=f"{enabled} enabled",
        severity=Severity.HIGH if not strong else (Severity.MEDIUM if weak else Severity.INFO),
        note=(
            (
                "No phishing-resistant method is enabled, so no amount of enrolment "
                "produces a strong posture. "
                if not strong
                else ""
            )
            + (f"{weak} interceptable methods (SMS, voice, email) are permitted." if weak else "")
        ).strip()
        or "Strong methods available.",
    )


def _security_defaults(p):
    return Observation(
        key="security_defaults",
        group="identity",
        label="Security defaults",
        value="On" if _get(p, "is_enabled") else "Off",
        severity=Severity.INFO,
        note=_get(p, "note", ""),
    )


def _password_policy(p):
    if not _get(p, "domain_count", 0):
        return None
    banned = _get(p, "banned_password_list_configured")
    onprem = _get(p, "on_premises_protection_enabled")
    return Observation(
        key="password_policy",
        group="identity",
        label="Password protection",
        value="Custom" if _get(p, "custom_settings_present") else "Defaults",
        severity=Severity.MEDIUM if not banned else Severity.INFO,
        note=(
            f"Lockout threshold {_get(p, 'lockout_threshold', 'not configured')}. "
            + (
                "Custom banned-password list configured. "
                if banned
                else "No custom banned-password list. "
            )
            + (
                "On-premises protection enabled."
                if onprem
                else "On-premises protection not enabled."
            )
        ),
    )


def _default_permissions(p):
    consent = _get(p, "user_consent_allowed")
    apps = _get(p, "allowed_to_create_apps")
    tenants = _get(p, "allowed_to_create_tenants")
    risky = sum([bool(consent), bool(apps), bool(tenants)])
    notes = []
    if consent:
        notes.append("users may consent to third-party apps reading their mail and files")
    if apps:
        notes.append("users may register applications")
    if tenants:
        notes.append("users may create tenants")
    return Observation(
        key="default_permissions",
        group="identity",
        label="Default user permissions",
        value="Permissive" if risky >= 2 else ("Mixed" if risky else "Restricted"),
        severity=Severity.HIGH if consent else (Severity.MEDIUM if risky else Severity.INFO),
        note=("; ".join(notes) or "Default user permissions are restricted.").capitalize() + ".",
    )


def _app_credentials(p):
    expired = _get(p, "expired_credentials", 0)
    expiring = _get(p, "expiring_within_30_days", 0)
    long_lived = _get(p, "credentials_over_two_years", 0)
    if not (expired or expiring or long_lived):
        return None
    return Observation(
        key="app_credentials",
        group="identity",
        label="Application credentials",
        value=f"{expiring} expiring",
        severity=Severity.MEDIUM if expiring else Severity.LOW,
        note=(
            f"{expired} already expired, {expiring} expire within 30 days, "
            f"{long_lived} valid beyond two years. An expired secret is an outage; "
            f"a never-expiring one is a standing risk."
        ),
    )


def _oauth_grants(p):
    total = _get(p, "grant_count", 0)
    if not total:
        return None
    high = _get(p, "high_impact_grant_count", 0)
    return Observation(
        key="oauth_grants",
        group="identity",
        label="Third-party OAuth access",
        value=str(total),
        severity=Severity.HIGH if high > 5 else (Severity.MEDIUM if high else Severity.INFO),
        note=(
            f"{high} grants carry mail, file or directory scopes. "
            f"{_get(p, 'tenant_wide_grants', 0)} were consented organisation-wide."
        ),
    )


def _devices(p):
    total = _get(p, "device_count", 0)
    if not total:
        return None
    return Observation(
        key="devices",
        group="identity",
        label="Registered devices",
        value=str(total),
        severity=Severity.MEDIUM if _get(p, "compliance_pct", 0) < 70 else Severity.INFO,
        note=(
            f"{_get(p, 'compliance_pct', 0)}% compliant, "
            f"{_get(p, 'managed_pct', 0)}% managed, "
            f"{_get(p, 'stale_90_days', 0)} not seen in 90 days."
        ),
    )


# --------------------------------------------------------------------------
# Purview and compliance
# --------------------------------------------------------------------------


def _audit_logging(p):
    enabled = _get(p, "unified_audit_enabled")
    return Observation(
        key="audit_logging",
        group="compliance",
        label="Unified audit logging",
        value="Enabled" if enabled else "Disabled",
        severity=Severity.CRITICAL if not enabled else Severity.INFO,
        note=(
            "Disabled. The evidence for any past incident does not exist and cannot be "
            "recovered retrospectively — this is the control everything else depends on "
            "after a breach."
            if not enabled
            else f"Admin audit retained for {_get(p, 'admin_audit_age_limit', 'unknown')}."
        ),
    )


def _sensitivity_labels(p):
    count = _get(p, "count", 0)
    return Observation(
        key="sensitivity_labels",
        group="compliance",
        label="Sensitivity labels",
        value=str(count),
        severity=Severity.HIGH if count == 0 else Severity.INFO,
        note=(
            "No classification scheme exists."
            if count == 0
            else f"{_get(p, 'with_encryption', 0)} apply encryption, "
            f"{_get(p, 'sublabel_count', 0)} are sublabels."
        ),
    )


def _label_publication(p):
    labels = _get(p, "label_count", 0)
    policies = _get(p, "count", 0)
    if not labels and not policies:
        return None
    orphaned = _get(p, "labels_authored_never_published")
    return Observation(
        key="label_publication",
        group="compliance",
        label="Label publication",
        value=f"{policies} policies",
        severity=Severity.HIGH if orphaned else Severity.INFO,
        note=(
            f"{labels} labels exist but no policy publishes them, so no user can apply any of them."
            if orphaned
            else f"{policies} policies publish labels to users."
        ),
    )


def _dlp(p):
    count = _get(p, "count", 0)
    if not count:
        return Observation(
            key="dlp",
            group="compliance",
            label="Data loss prevention",
            value="None",
            severity=Severity.HIGH,
            note="No DLP policy is configured.",
        )
    test = _get(p, "test_mode_count", 0)
    return Observation(
        key="dlp",
        group="compliance",
        label="DLP policies",
        value=str(count),
        severity=Severity.MEDIUM if test else Severity.INFO,
        note=(
            f"{_get(p, 'enabled_count', 0)} enabled, {test} in test mode. "
            f"Workload cover: Exchange {_get(p, 'covers_exchange', 0)}, "
            f"SharePoint {_get(p, 'covers_sharepoint', 0)}, "
            f"Teams {_get(p, 'covers_teams', 0)}, "
            f"endpoint {_get(p, 'covers_endpoint', 0)}."
        ),
    )


def _dlp_enforcement(p):
    active = _get(p, "active_count", 0)
    if not active:
        return None
    blocking = _get(p, "blocking_count", 0)
    return Observation(
        key="dlp_enforcement",
        group="compliance",
        label="DLP enforcement",
        value=f"{blocking} of {active} block",
        severity=Severity.HIGH
        if blocking == 0
        else (Severity.MEDIUM if blocking < active / 2 else Severity.INFO),
        note=(
            f"{_get(p, 'notify_only_count', 0)} rules only notify. A rule that does not "
            f"block prevents nothing — it records that it happened."
        ),
    )


def _retention(p):
    count = _get(p, "count", 0)
    return Observation(
        key="retention",
        group="compliance",
        label="Retention policies",
        value=str(count),
        severity=Severity.MEDIUM if count == 0 else Severity.INFO,
        note=(
            "No retention policy is configured, so nothing is preserved or disposed of "
            "on a defined schedule."
            if count == 0
            else f"{_get(p, 'enabled_count', 0)} enabled, "
            f"{_get(p, 'locked_count', 0)} under irreversible preservation lock."
        ),
    )


def _retention_labels(p):
    count = _get(p, "count", 0)
    if not count:
        return None
    orphaned = _get(p, "labels_authored_never_published")
    return Observation(
        key="retention_labels",
        group="compliance",
        label="Retention labels",
        value=str(count),
        severity=Severity.MEDIUM if orphaned else Severity.INFO,
        note=(
            "Authored but never published, so they retain nothing."
            if orphaned
            else f"{_get(p, 'record_label_count', 0)} record labels, "
            f"{_get(p, 'regulatory_record_count', 0)} regulatory records."
        ),
    )


def _alert_policies(p):
    active = _get(p, "active_count", 0)
    if not _get(p, "count", 0):
        return None
    return Observation(
        key="alert_policies",
        group="compliance",
        label="Compliance alert policies",
        value=str(active),
        severity=Severity.MEDIUM if _get(p, "disabled_count", 0) > active else Severity.INFO,
        note=(
            f"{_get(p, 'high_severity_count', 0)} high severity, "
            f"{_get(p, 'disabled_count', 0)} disabled."
        ),
    )


def _purview_coverage(p):
    unavailable = _get(p, "unavailable", [])
    if not unavailable:
        return None
    areas = [item.get("area") for item in unavailable if item.get("area")]
    return Observation(
        key="purview_coverage",
        group="compliance",
        label="Not collectable",
        value=str(len(areas)),
        severity=Severity.INFO,
        note=(
            "Areas with no app-only surface, or gated behind a licence this tenant does "
            "not hold. They are absent from this analysis rather than assessed clean, "
            "and need capturing manually if they matter to the engagement."
        ),
        detail=[f"{item.get('area')} — {item.get('reason', '')[:120]}" for item in unavailable],
    )


# --------------------------------------------------------------------------
# Data and residency
# --------------------------------------------------------------------------


def _cross_border(p):
    total = _get(p, "total_accounts", 0)
    if not total:
        return None
    crossing = _get(p, "cross_border_replicated", 0)
    detail = [
        f"{a.get('name')} — {a.get('location')} → {a.get('paired_region')}"
        for a in _get(p, "cross_border_detail", [])[:10]
    ]
    return Observation(
        key="cross_border",
        group="data",
        label="Cross-border replication",
        value=f"{crossing} of {total}",
        severity=Severity.HIGH if crossing else Severity.INFO,
        note=(
            "Geo-redundant storage replicates to its paired region automatically. "
            "Almost no customer knows this, and no self-assessment surfaces it."
            if crossing
            else "No storage account replicates across a national border."
        ),
        detail=detail,
    )


def _residency(p):
    total = _get(p, "total_resources", 0)
    if not total:
        return None
    outside = _get(p, "resources_outside_home_country", 0)
    regions = [r.get("region") for r in _get(p, "regions", [])[:6] if r.get("region")]
    return Observation(
        key="residency",
        group="data",
        label="Resources outside home country",
        value=f"{_get(p, 'outside_home_country_pct', 0)}%",
        severity=Severity.MEDIUM if outside else Severity.INFO,
        note=f"{outside} of {total} resources. Regions in use: {', '.join(regions) or 'none'}.",
    )


def _encryption(p):
    total = _get(p, "total_accounts", 0)
    if not total:
        return None
    insecure = _get(p, "insecure_transport_count", 0)
    cmk = _get(p, "cmk_coverage_pct", 0)
    return Observation(
        key="storage_encryption",
        group="data",
        label="Customer-managed keys",
        value=f"{cmk}%",
        severity=Severity.HIGH if insecure else Severity.INFO,
        note=(
            f"{_get(p, 'customer_managed_keys', 0)} of {total} storage accounts use CMK. "
            + (f"{insecure} permit unencrypted transport." if insecure else "All require HTTPS.")
        ),
    )


def _keyvault(p):
    total = _get(p, "vault_count", 0)
    if not total:
        return None
    unprotected = _get(p, "without_purge_protection", 0)
    public = _get(p, "publicly_accessible", 0)
    severity = Severity.HIGH if public else (Severity.MEDIUM if unprotected else Severity.INFO)
    return Observation(
        key="keyvault",
        group="data",
        label="Key Vaults",
        value=str(total),
        severity=severity,
        note=(
            f"{unprotected} without purge protection, {public} reachable from the "
            f"public internet. Without purge protection a deleted vault — and every "
            f"key in it — can be destroyed permanently."
        ),
    )


# --------------------------------------------------------------------------
# Governance
# --------------------------------------------------------------------------


def _policy(p):
    total = _get(p, "assignment_count", 0)
    if not total:
        return Observation(
            key="policy",
            group="governance",
            label="Policy assignments",
            value="None",
            severity=Severity.MEDIUM,
            note="No Azure Policy is assigned in the subscriptions read.",
        )
    not_enforced = _get(p, "not_enforced_count", 0)
    return Observation(
        key="policy",
        group="governance",
        label="Policy assignments",
        value=str(total),
        severity=Severity.MEDIUM if not_enforced else Severity.INFO,
        note=(
            f"{not_enforced} set to not enforce — present, but blocking nothing."
            if not_enforced
            else "All assignments enforce."
        ),
    )


def _orphaned_definitions(p):
    orphaned = _get(p, "orphaned_count", 0)
    if not _get(p, "custom_definition_count", 0):
        return None
    return Observation(
        key="orphaned_policy",
        group="governance",
        label="Orphaned policy definitions",
        value=str(orphaned),
        severity=Severity.LOW if orphaned else Severity.INFO,
        note="Authored governance that was never assigned, so it takes no effect.",
    )


def _rbac(p):
    total = _get(p, "assignment_count", 0)
    if not total:
        return None
    owners = _get(p, "owner_count", 0)
    direct = _get(p, "direct_user_assignments", 0)
    return Observation(
        key="rbac",
        group="governance",
        label="Azure role assignments",
        value=str(total),
        severity=Severity.MEDIUM if _pct(direct, total) > 50 else Severity.INFO,
        note=(
            f"{owners} Owner assignments. {direct} granted directly to users rather "
            f"than through groups."
        ),
    )


# --------------------------------------------------------------------------
# Estate and licensing
# --------------------------------------------------------------------------


def _organisation(p):
    if not _get(p, "found"):
        return None
    return Observation(
        key="organisation",
        group="estate",
        label="Tenant",
        value=_get(p, "display_name", "") or "unknown",
        severity=Severity.INFO,
        note=(
            f"Country {_get(p, 'country_code', '—')}; "
            f"preferred data location {_get(p, 'preferred_data_location') or 'not set'}; "
            f"{_get(p, 'user_count', 0)} enabled users."
        ),
    )


def _licensing(p):
    enabled = _get(p, "total_enabled", 0)
    if not enabled:
        return None
    unassigned = _get(p, "total_unassigned", 0)
    return Observation(
        key="licensing",
        group="estate",
        label="Licence utilisation",
        value=f"{_get(p, 'utilisation_pct', 0)}%",
        severity=Severity.LOW if _pct(unassigned, enabled) > 30 else Severity.INFO,
        note=f"{unassigned} of {enabled} licences unassigned across "
        f"{_get(p, 'sku_count', 0)} SKUs.",
    )


def _copilot(p):
    if not _get(p, "has_copilot"):
        return None
    purchased = _get(p, "copilot_seats_purchased", 0)
    consumed = _get(p, "copilot_seats_consumed", 0)
    return Observation(
        key="copilot",
        group="estate",
        label="Copilot seats assigned",
        value=f"{consumed} of {purchased}",
        severity=(
            Severity.HIGH
            if purchased and not consumed
            else (Severity.MEDIUM if _pct(consumed, purchased) < 70 else Severity.INFO)
        ),
        note="Purchased entitlement that is not assigned reaches nobody.",
    )


def _domains(p):
    total = _get(p, "domain_count", 0)
    if not total:
        return None
    federated = _get(p, "federated_count", 0)
    return Observation(
        key="domains",
        group="estate",
        label="Verified domains",
        value=str(total),
        severity=Severity.MEDIUM if federated else Severity.INFO,
        note=(
            f"{federated} federated — authentication happens outside this tenant."
            if federated
            else "All domains authenticate in-tenant."
        ),
    )


# --------------------------------------------------------------------------
# Cost
# --------------------------------------------------------------------------


def _cost_waste(p):
    items = _get(p, "total_waste_items", 0)
    return Observation(
        key="cost_waste",
        group="cost",
        label="Identifiable waste",
        value=str(items),
        severity=Severity.LOW if items else Severity.INFO,
        note=(
            f"{_get(p, 'unattached_disk_count', 0)} unattached disks "
            f"({_get(p, 'unattached_disk_gb', 0)} GB), "
            f"{_get(p, 'idle_public_ip_count', 0)} idle public IPs, "
            f"{_get(p, 'stopped_not_deallocated_count', 0)} VMs stopped but still "
            f"billing for compute."
        ),
    )


# --------------------------------------------------------------------------

RULES: list[Rule] = [
    Rule("mfa_coverage", "identity", "MFA coverage", "entra.mfa_coverage", _mfa_coverage),
    Rule("admins_mfa", "identity", "Admin MFA", "entra.mfa_coverage", _admins_without_mfa),
    Rule("phishing", "identity", "Phishing-resistant", "entra.mfa_coverage", _phishing_resistant),
    Rule("ca", "identity", "Conditional Access", "entra.conditional_access", _conditional_access),
    Rule("legacy", "identity", "Legacy auth", "entra.conditional_access", _legacy_auth),
    Rule("gadmins", "identity", "Global Admins", "graph.directory_roles", _global_admins),
    Rule("guests", "identity", "Guests", "entra.guest_accounts", _guests),
    Rule("geo", "identity", "Admin geography", "entra.privileged_signin_geo", _admin_geography),
    # Entra security configuration
    Rule("authmethods", "identity", "Auth methods", "entra.auth_methods_policy", _auth_methods),
    Rule(
        "secdefaults",
        "identity",
        "Security defaults",
        "entra.security_defaults",
        _security_defaults,
    ),
    Rule("password", "identity", "Password policy", "entra.password_policy", _password_policy),
    Rule(
        "defaultperms",
        "identity",
        "Default permissions",
        "entra.authorization_policy",
        _default_permissions,
    ),
    Rule("appcreds", "identity", "App credentials", "entra.app_credentials", _app_credentials),
    Rule("oauth", "identity", "OAuth grants", "entra.oauth_grants", _oauth_grants),
    Rule("devices", "identity", "Devices", "entra.devices", _devices),
    # Purview and compliance
    Rule("audit", "compliance", "Audit logging", "purview.audit_retention", _audit_logging),
    Rule(
        "labels",
        "compliance",
        "Sensitivity labels",
        "purview.sensitivity_labels",
        _sensitivity_labels,
    ),
    Rule(
        "labelpub", "compliance", "Label publication", "purview.label_policies", _label_publication
    ),
    Rule("dlp", "compliance", "DLP", "purview.dlp_policies", _dlp),
    Rule("dlprules", "compliance", "DLP enforcement", "purview.dlp_rules", _dlp_enforcement),
    Rule("retention", "compliance", "Retention", "purview.retention", _retention),
    Rule(
        "retlabels", "compliance", "Retention labels", "purview.retention_labels", _retention_labels
    ),
    Rule("alerts", "compliance", "Alert policies", "purview.alert_policies", _alert_policies),
    Rule("pvcoverage", "compliance", "Coverage", "purview.coverage", _purview_coverage),
    Rule("xborder", "data", "Cross-border", "azure.storage_replication", _cross_border),
    Rule("residency", "data", "Residency", "azure.resource_regions", _residency),
    Rule("encryption", "data", "Encryption", "azure.storage_encryption", _encryption),
    Rule("keyvault", "data", "Key Vaults", "azure.keyvault", _keyvault),
    Rule("policy", "governance", "Policy", "azure.policy_assignments", _policy),
    Rule(
        "orphan", "governance", "Orphaned policy", "azure.policy_definitions", _orphaned_definitions
    ),
    Rule("rbac", "governance", "RBAC", "azure.rbac_assignments", _rbac),
    Rule("org", "estate", "Tenant", "graph.organization", _organisation),
    Rule("licensing", "estate", "Licensing", "graph.subscribed_skus", _licensing),
    Rule("copilot", "estate", "Copilot", "graph.subscribed_skus", _copilot),
    Rule("domains", "estate", "Domains", "graph.domains", _domains),
    Rule("cost", "cost", "Cost waste", "azure.cost_waste", _cost_waste),
]

_SEVERITY_RANK = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.MEDIUM: 2,
    Severity.LOW: 3,
    Severity.INFO: 4,
}


def analyse_run(run) -> dict:
    """Produce grouped observations for a completed run."""
    from .models import ResultStatus

    payloads = {
        r.collector_key: r.payload
        for r in run.results.filter(status=ResultStatus.OK)
        if isinstance(r.payload, dict)
    }

    observations: list[Observation] = []
    for rule in RULES:
        payload = payloads.get(rule.collector)
        if payload is None:
            continue
        try:
            observation = rule.evaluate(payload)
        except Exception:  # a malformed payload must not break the whole view
            continue
        if observation is not None:
            observation.collector = rule.collector
            observations.append(observation)

    grouped = []
    for code, title in GROUPS:
        items = [o for o in observations if o.group == code]
        if not items:
            continue
        items.sort(key=lambda o: _SEVERITY_RANK.get(o.severity, 9))
        grouped.append({"code": code, "title": title, "observations": items})

    counts = dict.fromkeys(_SEVERITY_RANK, 0)
    for observation in observations:
        counts[observation.severity] = counts.get(observation.severity, 0) + 1

    return {
        "groups": grouped,
        "counts": counts,
        "total": len(observations),
        "attention": [
            o
            for o in sorted(observations, key=lambda o: _SEVERITY_RANK.get(o.severity, 9))
            if o.severity in (Severity.CRITICAL, Severity.HIGH)
        ],
    }
