"""Purview compliance collectors via the Tier B sidecar. BUILD_PLAN §6.5.

Each collector reads one area of the script's output. They share a script but
not a run: caching one connection across collectors would let a single failure
silently corrupt several results.

The labels-versus-policies distinction runs through several of these. Kenchic
had seven labels and zero policies — the inventory looked healthy and reached
nobody. The same trap exists for DLP (policies in test mode), retention (labels
never published) and alerts (policies disabled).
"""

from apps.collectors.registry import register_collector

from .runner import PowerShellCollector

SCRIPT = "collect_purview.ps1"


def _count_enabled(items, key="Enabled"):
    return sum(1 for item in items if item.get(key))


def _is_test_mode(mode) -> bool:
    return "test" in str(mode or "").lower()


def _available(document: dict, area: str) -> bool:
    """False when the area's cmdlet does not exist in this tenant.

    An unavailable area yields an empty list, which would otherwise read as
    "no policies configured" — a finding about configuration when the truth is
    a finding about licensing.
    """
    return area not in {u.get("area") for u in document.get("unavailable") or []}


def _policy_settings(policy: dict) -> dict[str, str]:
    """Label policy advanced settings arrive as "[key, value]" strings."""
    settings = {}
    for raw in policy.get("Settings") or []:
        key, _, value = str(raw).strip("[] ").partition(",")
        settings[key.strip().lower()] = value.strip().lower()
    return settings


# --------------------------------------------------------------------------
# Information protection
# --------------------------------------------------------------------------


@register_collector
class SensitivityLabelsCollector(PowerShellCollector):
    key = "purview.sensitivity_labels"
    display_name = "Sensitivity label inventory"
    script = SCRIPT
    payload_key = "labels"
    endpoint = "Get-Label"
    answers = ["DATA-030"]
    is_optional = True

    def shape(self, document):
        labels = document.get("labels") or []
        return {
            "count": len(labels),
            "active_count": sum(1 for label in labels if not label.get("Disabled")),
            "disabled_count": sum(1 for label in labels if label.get("Disabled")),
            "with_encryption": sum(1 for label in labels if label.get("HasEncryption")),
            "with_watermark": sum(1 for label in labels if label.get("HasWatermark")),
            # Double Key Encryption: content Microsoft cannot decrypt, because
            # the second key never leaves the customer.
            "dke_label_count": sum(1 for label in labels if label.get("HasDoubleKeyEncryption")),
            "sublabel_count": sum(1 for label in labels if label.get("ParentId")),
            "labels": labels,
        }


@register_collector
class LabelPoliciesCollector(PowerShellCollector):
    """Whether labels actually reach users, as distinct from existing."""

    key = "purview.label_policies"
    display_name = "Published label policies"
    script = SCRIPT
    payload_key = "label_policies"
    endpoint = "Get-LabelPolicy"
    answers = ["DATA-031"]
    is_optional = True

    def shape(self, document):
        policies = document.get("label_policies") or []
        labels = document.get("labels") or []
        published = set()
        for policy in policies:
            for label in policy.get("Labels") or []:
                published.add(str(label))
        live = [p for p in policies if p.get("Enabled", True)]
        settings = [_policy_settings(p) for p in live]
        return {
            "count": len(policies),
            "enabled_count": _count_enabled(policies),
            "label_count": len(labels),
            "mandatory_labelling": any(s.get("mandatory") == "true" for s in settings),
            "default_label_set": any(
                s.get("defaultlabelid") not in (None, "", "none") for s in settings
            ),
            "downgrade_justification": any(
                s.get("requiredowngradejustification") == "true" for s in settings
            ),
            # The headline: authored but never published reaches nobody.
            "labels_authored_never_published": len(labels) > 0 and len(policies) == 0,
            "published_label_references": len(published),
            "policies": policies,
        }


@register_collector
class AutoLabellingCollector(PowerShellCollector):
    key = "purview.auto_labelling"
    display_name = "Automatic labelling policies"
    script = SCRIPT
    payload_key = "auto_label_policies"
    endpoint = "Get-AutoSensitivityLabelPolicy"
    answers = ["DATA-030"]
    is_optional = True

    def shape(self, document):
        policies = document.get("auto_label_policies") or []
        enforced = [
            p for p in policies if p.get("Enabled", True) and str(p.get("Mode")) == "Enable"
        ]
        return {
            "available": _available(document, "auto_label_policies"),
            "count": len(policies),
            "enabled_count": _count_enabled(policies),
            "enforced_count": len(enforced),
            "enforced_covers_files": any(
                p.get("SharePointLocation") or p.get("OneDriveLocation") for p in enforced
            ),
            "enforced_covers_email": any(p.get("ExchangeLocation") for p in enforced),
            # Simulation mode classifies nothing; it only reports what it would do.
            "simulation_count": sum(
                1 for p in policies if "simulat" in str(p.get("Mode", "")).lower()
            ),
            "policies": policies,
        }


# --------------------------------------------------------------------------
# Data loss prevention
# --------------------------------------------------------------------------


@register_collector
class DlpPoliciesCollector(PowerShellCollector):
    key = "purview.dlp_policies"
    display_name = "DLP policy inventory"
    script = SCRIPT
    payload_key = "dlp_policies"
    endpoint = "Get-DlpCompliancePolicy"
    answers = ["DATA-032"]
    is_optional = True

    WORKLOADS = [
        ("ExchangeLocation", "exchange"),
        ("SharePointLocation", "sharepoint"),
        ("OneDriveLocation", "onedrive"),
        ("TeamsLocation", "teams"),
        ("EndpointDlpLocation", "endpoint"),
    ]

    def shape(self, document):
        policies = document.get("dlp_policies") or []
        coverage = {}
        for field, name in self.WORKLOADS:
            coverage[f"covers_{name}"] = sum(1 for p in policies if p.get(field))
        return {
            "available": _available(document, "dlp_policies"),
            "count": len(policies),
            "enabled_count": _count_enabled(policies),
            "enforced_count": sum(
                1 for p in policies if p.get("Enabled", True) and not _is_test_mode(p.get("Mode"))
            ),
            # A policy in test mode blocks nothing. That is a materially
            # different posture from an enforced one and must not be conflated.
            "test_mode_count": sum(1 for p in policies if _is_test_mode(p.get("Mode"))),
            **coverage,
            "policies": policies,
        }


@register_collector
class DlpRulesCollector(PowerShellCollector):
    """What DLP actually detects and does — the policy alone does not say."""

    key = "purview.dlp_rules"
    display_name = "DLP rules and enforcement actions"
    script = SCRIPT
    payload_key = "dlp_rules"
    endpoint = "Get-DlpComplianceRule"
    answers = ["DATA-032"]
    is_optional = True

    def shape(self, document):
        rules = document.get("dlp_rules") or []
        active = [r for r in rules if not r.get("Disabled")]
        blocking = [r for r in active if r.get("BlockAccess")]
        sensitive_types = set()
        for rule in rules:
            for name in str(rule.get("SensitiveTypes") or "").split(";"):
                if name.strip():
                    sensitive_types.add(name.strip())
        return {
            "count": len(rules),
            "active_count": len(active),
            # Rules that only notify are advisory. A DLP estate with no blocking
            # rule prevents nothing, whatever the policy count suggests.
            "blocking_count": len(blocking),
            "notify_only_count": len(active) - len(blocking),
            "alerting_count": sum(1 for r in active if r.get("GenerateAlert")),
            "distinct_sensitive_types": len(sensitive_types),
            "sensitive_types": sorted(sensitive_types)[:50],
            "rules": rules,
        }


# --------------------------------------------------------------------------
# Data lifecycle and records management
# --------------------------------------------------------------------------


@register_collector
class RetentionPoliciesCollector(PowerShellCollector):
    key = "purview.retention"
    display_name = "Retention policies"
    script = SCRIPT
    payload_key = "retention_policies"
    endpoint = "Get-RetentionCompliancePolicy"
    answers = ["DATA-033", "OPS-021"]
    is_optional = True

    def shape(self, document):
        policies = document.get("retention_policies") or []
        return {
            "count": len(policies),
            "enabled_count": _count_enabled(policies),
            # Preservation lock cannot be undone — worth surfacing separately
            # because it is irreversible and often applied unknowingly.
            "locked_count": sum(1 for p in policies if p.get("RestrictiveRetention")),
            "covers_exchange": sum(1 for p in policies if p.get("ExchangeLocation")),
            "covers_sharepoint": sum(1 for p in policies if p.get("SharePointLocation")),
            "covers_teams": sum(1 for p in policies if p.get("TeamsChatLocation")),
            "policies": policies,
        }


@register_collector
class RetentionLabelsCollector(PowerShellCollector):
    key = "purview.retention_labels"
    display_name = "Retention labels and records"
    script = SCRIPT
    payload_key = "retention_labels"
    endpoint = "Get-ComplianceTag"
    answers = ["DATA-033"]
    is_optional = True

    def shape(self, document):
        labels = document.get("retention_labels") or []
        rules = document.get("retention_label_policies") or []
        return {
            "count": len(labels),
            "record_label_count": sum(1 for label in labels if label.get("IsRecordLabel")),
            "regulatory_record_count": sum(1 for label in labels if label.get("RegulatoryRecord")),
            "published_rule_count": len(rules),
            # Same trap as sensitivity labels: authored but never published.
            "labels_authored_never_published": len(labels) > 0 and len(rules) == 0,
            "labels": labels,
        }


# --------------------------------------------------------------------------
# Insider risk, barriers and communications
# --------------------------------------------------------------------------


@register_collector
class InformationBarriersCollector(PowerShellCollector):
    key = "purview.information_barriers"
    display_name = "Information barriers"
    script = SCRIPT
    payload_key = "information_barriers"
    endpoint = "Get-InformationBarrierPolicy"
    answers = ["DATA-034"]
    is_optional = True

    def shape(self, document):
        policies = document.get("information_barriers") or []
        segments = document.get("ib_segments") or []
        return {
            "policy_count": len(policies),
            "segment_count": len(segments),
            "active_count": sum(1 for p in policies if str(p.get("State", "")).lower() == "active"),
            "policies": policies,
            "segments": segments,
        }


@register_collector
class CommunicationComplianceCollector(PowerShellCollector):
    key = "purview.communication_compliance"
    display_name = "Communication compliance policies"
    script = SCRIPT
    payload_key = "communication_policies"
    endpoint = "Get-SupervisoryReviewPolicyV2"
    answers = ["DATA-035"]
    is_optional = True

    def shape(self, document):
        policies = document.get("communication_policies") or []
        return {
            "available": _available(document, "communication_policies"),
            "count": len(policies),
            "enabled_count": _count_enabled(policies),
            "policies": policies,
        }


@register_collector
class InsiderRiskCollector(PowerShellCollector):
    key = "purview.insider_risk"
    display_name = "Insider risk management policies"
    script = SCRIPT
    payload_key = "insider_risk_policies"
    endpoint = "Get-InsiderRiskPolicy"
    answers = ["DATA-036"]
    is_optional = True

    def shape(self, document):
        policies = document.get("insider_risk_policies") or []
        return {
            "available": _available(document, "insider_risk_policies"),
            "count": len(policies),
            "enabled_count": _count_enabled(policies),
            "policies": policies,
        }


# --------------------------------------------------------------------------
# Forensic readiness
# --------------------------------------------------------------------------


@register_collector
class AuditRetentionCollector(PowerShellCollector):
    """Whether an incident could be investigated at all, after the fact."""

    key = "purview.audit_retention"
    display_name = "Unified audit log configuration"
    script = SCRIPT
    payload_key = "audit_config"
    endpoint = "Get-AdminAuditLogConfig"
    answers = ["OPS-022"]
    is_optional = True

    def shape(self, document):
        config = document.get("audit_config") or {}
        policies = document.get("audit_retention_policies") or []
        return {
            # If this was off, the evidence for any past incident does not exist
            # and cannot be recovered retrospectively.
            "unified_audit_enabled": bool(config.get("UnifiedAuditLogIngestionEnabled")),
            "admin_audit_enabled": bool(config.get("AdminAuditLogEnabled")),
            "admin_audit_age_limit": config.get("AdminAuditLogAgeLimit"),
            "custom_retention_policy_count": len(policies),
            "retention_policies": policies,
        }


@register_collector
class EdiscoveryCollector(PowerShellCollector):
    key = "purview.ediscovery"
    display_name = "eDiscovery cases"
    script = SCRIPT
    payload_key = "ediscovery_cases"
    endpoint = "Get-ComplianceCase"
    answers = ["OPS-023"]
    is_optional = True

    def shape(self, document):
        cases = document.get("ediscovery_cases") or []
        return {
            "count": len(cases),
            "active_count": sum(
                1 for case in cases if str(case.get("Status", "")).lower() == "active"
            ),
            "cases": cases,
        }


@register_collector
class AlertPoliciesCollector(PowerShellCollector):
    key = "purview.alert_policies"
    display_name = "Compliance alert policies"
    script = SCRIPT
    payload_key = "alert_policies"
    endpoint = "Get-ProtectionAlert"
    answers = ["OPS-024"]
    is_optional = True

    def shape(self, document):
        alerts = document.get("alert_policies") or []
        active = [a for a in alerts if not a.get("Disabled")]
        return {
            "count": len(alerts),
            "active_count": len(active),
            "disabled_count": len(alerts) - len(active),
            "high_severity_count": sum(
                1 for a in active if str(a.get("Severity", "")).lower() == "high"
            ),
            "alerts": alerts,
        }


@register_collector
class PurviewCoverageCollector(PowerShellCollector):
    """What Purview areas could not be collected at all.

    Recorded as evidence in its own right. A report that simply omits Compliance
    Manager reads as though it were assessed and found clean; §13.6 requires the
    gap to be visible instead.
    """

    key = "purview.coverage"
    display_name = "Purview collection coverage"
    script = SCRIPT
    payload_key = "unavailable"
    endpoint = "n/a"
    answers = ["OPS-025"]
    is_optional = True

    def shape(self, document):
        unavailable = document.get("unavailable") or []
        errors = document.get("errors") or []
        return {
            "unavailable_count": len(unavailable),
            "unavailable": unavailable,
            "error_count": len(errors),
            "errors": errors,
            "areas_requiring_manual_capture": [item.get("area") for item in unavailable],
        }
