"""Exchange Online and Defender for Office 365 security, via the Tier B sidecar.

Email is still the most common way in. These collectors answer whether links
and attachments are detonated, whether the organisation's domains can be
spoofed, and whether mail can be silently forwarded out.

Areas the tenant is not licensed for (Safe Links and Safe Attachments need
Defender for Office 365) come back as ``available: False`` — never as an empty
configuration that would read as "nothing enabled".
"""

from __future__ import annotations

import logging

from apps.collectors.registry import register_collector

from .runner import PowerShellCollector

logger = logging.getLogger(__name__)

SCRIPT = "collect_exo_security.ps1"


def _available(document: dict, *areas: str) -> bool:
    missing = {u.get("area") for u in document.get("unavailable") or []}
    return not (set(areas) & missing)


def _enabled_rule_policies(rules, policy_field) -> set[str]:
    return {
        r.get(policy_field) for r in rules or [] if str(r.get("State", "")).lower() == "enabled"
    }


def _preset_enabled(document) -> bool:
    return any(
        str(r.get("State", "")).lower() == "enabled"
        for r in document.get("preset_policy_rules") or []
    )


class ExchangeSecurityCollector(PowerShellCollector):
    service = "exchange_security"
    script = SCRIPT
    is_optional = True


@register_collector
class ThreatProtectionCollector(ExchangeSecurityCollector):
    key = "exchange.threat_protection"
    display_name = "Defender for Office 365 and anti-phishing"
    payload_key = "safe_links_policies"
    endpoint = "Get-SafeLinksPolicy / Get-SafeAttachmentPolicy / Get-AntiPhishPolicy"
    answers = ["SEC-004"]

    def shape(self, document):
        mdo = _available(document, "safe_links_policies", "safe_attachment_policies")
        preset = _preset_enabled(document)

        live_links = _enabled_rule_policies(document.get("safe_links_rules"), "SafeLinksPolicy")
        links = [
            p for p in document.get("safe_links_policies") or [] if p.get("Name") in live_links
        ]
        live_attach = _enabled_rule_policies(
            document.get("safe_attachment_rules"), "SafeAttachmentPolicy"
        )
        attachments = [
            p
            for p in document.get("safe_attachment_policies") or []
            if p.get("Name") in live_attach and p.get("Enable")
        ]
        atp = document.get("atp_policy") or {}

        phish = [p for p in document.get("anti_phish_policies") or [] if p.get("Enabled", True)]
        return {
            "mdo_available": mdo,
            "preset_policy_enabled": preset,
            # Preset Standard/Strict policies switch these on without any
            # custom policy existing, so either path counts.
            "safe_links_enabled": preset or any(p.get("EnableSafeLinksForEmail") for p in links),
            "safe_links_click_through_blocked": preset
            or any(
                p.get("EnableSafeLinksForEmail") and not p.get("AllowClickThrough") for p in links
            ),
            "safe_attachments_enabled": preset
            or any(str(p.get("Action")) in ("Block", "DynamicDelivery") for p in attachments),
            "safe_attachments_for_files": bool(atp.get("EnableATPForSPOTeamsODB")),
            "safe_docs_enabled": bool(atp.get("EnableSafeDocs")),
            "spoof_intelligence_enabled": any(p.get("EnableSpoofIntelligence") for p in phish),
            "impersonation_protection_enabled": preset
            or any(
                p.get("EnableTargetedUserProtection")
                or p.get("EnableOrganizationDomainsProtection")
                for p in phish
            ),
            "mailbox_intelligence_enabled": preset
            or any(p.get("EnableMailboxIntelligenceProtection") for p in phish),
            "honor_dmarc": any(p.get("HonorDmarcPolicy") for p in phish),
        }


@register_collector
class MailFlowHardeningCollector(ExchangeSecurityCollector):
    key = "exchange.mail_flow"
    display_name = "Mail forwarding, SMTP AUTH and auditing"
    payload_key = "transport_config"
    endpoint = "Get-TransportConfig / Get-OrganizationConfig / Get-HostedOutboundSpamFilterPolicy"
    answers = ["SEC-004", "OPS-022"]

    def shape(self, document):
        outbound = document.get("outbound_spam_policies") or []
        transport = document.get("transport_config") or {}
        org = document.get("organization_config") or {}
        tagging = document.get("external_in_outlook") or []
        # "Automatic" is Microsoft-controlled and currently means Off; only an
        # explicit "On" permits external auto-forwarding.
        forwarding_allowed = [
            p.get("Name") for p in outbound if p.get("AutoForwardingMode") == "On"
        ]
        return {
            "external_forwarding_allowed": bool(forwarding_allowed),
            "forwarding_policies": forwarding_allowed,
            "smtp_auth_disabled": bool(transport.get("SmtpClientAuthenticationDisabled")),
            "modern_auth_enabled": bool(org.get("OAuth2ClientProfileEnabled", True)),
            "mailbox_audit_enabled": not org.get("AuditDisabled", False),
            "external_sender_tagging": any(t.get("Enabled") for t in tagging),
        }


@register_collector
class InformationRightsCollector(ExchangeSecurityCollector):
    key = "exchange.irm"
    display_name = "Azure Rights Management in Exchange"
    payload_key = "irm_config"
    endpoint = "Get-IRMConfiguration"
    answers = ["DATA-020", "DATA-031"]

    def shape(self, document):
        irm = document.get("irm_config") or {}
        return {
            "azure_rms_licensing_enabled": bool(irm.get("AzureRMSLicensingEnabled")),
            "internal_licensing_enabled": bool(irm.get("InternalLicensingEnabled")),
            "simplified_client_access": bool(irm.get("SimplifiedClientAccessEnabled")),
        }


# --------------------------------------------------------------------------
# Email authentication — DKIM from Exchange, SPF and DMARC from public DNS
# --------------------------------------------------------------------------


def txt_records(name: str) -> list[str]:
    """Public TXT records for a name. Module-level so tests can replace it."""
    import dns.exception
    import dns.resolver

    try:
        answer = dns.resolver.resolve(name, "TXT", lifetime=10)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer, dns.resolver.NoNameservers):
        return []
    except dns.exception.Timeout:
        logger.warning("DNS timeout resolving TXT %s", name)
        raise
    return [b"".join(record.strings).decode("utf-8", "replace") for record in answer]


def dmarc_policy(records: list[str]) -> str | None:
    for record in records:
        if record.lower().startswith("v=dmarc1"):
            for part in record.split(";"):
                key, _, value = part.strip().partition("=")
                if key.strip().lower() == "p":
                    return value.strip().lower()
            return "none"
    return None


@register_collector
class EmailAuthenticationCollector(ExchangeSecurityCollector):
    key = "exchange.email_authentication"
    display_name = "SPF, DKIM and DMARC for sending domains"
    payload_key = "dkim_configs"
    endpoint = "Get-DkimSigningConfig + public DNS TXT"
    answers = ["SEC-005"]

    def shape(self, document):
        domains = [
            str(d.get("DomainName")).lower()
            for d in document.get("accepted_domains") or []
            if d.get("DomainType") == "Authoritative"
            and not str(d.get("DomainName")).lower().endswith(".onmicrosoft.com")
        ]
        dkim = {
            str(c.get("Domain")).lower(): bool(c.get("Enabled"))
            for c in document.get("dkim_configs") or []
        }

        rows = []
        for domain in domains:
            spf = any(r.lower().startswith("v=spf1") for r in txt_records(domain))
            policy = dmarc_policy(txt_records(f"_dmarc.{domain}"))
            rows.append(
                {
                    "domain": domain,
                    "spf": spf,
                    "dkim": dkim.get(domain, False),
                    "dmarc_policy": policy or "missing",
                }
            )

        def failing(test):
            return [r["domain"] for r in rows if test(r)]

        missing_dmarc = failing(lambda r: r["dmarc_policy"] == "missing")
        unenforced = failing(lambda r: r["dmarc_policy"] == "none")
        return {
            "domain_count": len(rows),
            "domains_without_spf": len(failing(lambda r: not r["spf"])),
            "domains_without_spf_names": failing(lambda r: not r["spf"]),
            "domains_without_dkim": len(failing(lambda r: not r["dkim"])),
            "domains_without_dkim_names": failing(lambda r: not r["dkim"]),
            "domains_without_dmarc": len(missing_dmarc),
            "domains_without_dmarc_names": missing_dmarc,
            # p=none only reports; it stops no spoofed message.
            "domains_dmarc_not_enforced": len(unenforced),
            "domains_dmarc_not_enforced_names": unenforced,
            "domains": rows,
        }


@register_collector
class ProviderAccessControlsCollector(ExchangeSecurityCollector):
    """Whether Microsoft can reach customer content, and whose keys protect it."""

    key = "exchange.provider_controls"
    display_name = "Customer Lockbox and Customer Key"
    payload_key = "organization_config"
    endpoint = "Get-OrganizationConfig / Get-DataEncryptionPolicy"
    answers = ["SOV-030", "SOV-012"]

    def shape(self, document):
        org = document.get("organization_config") or {}
        policies = [
            *(document.get("data_encryption_policies") or []),
            *(document.get("m365_encryption_policies") or []),
        ]
        return {
            "customer_lockbox_enabled": bool(org.get("CustomerLockBoxEnabled")),
            "customer_key_available": _available(
                document, "data_encryption_policies", "m365_encryption_policies"
            ),
            "customer_key_policy_count": sum(1 for p in policies if p.get("Enabled", True)),
        }
