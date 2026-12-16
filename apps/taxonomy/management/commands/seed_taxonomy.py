"""Seed the canonical control taxonomy. BUILD_PLAN §2.3, §9 Phase 1.

Built from published bases so the taxonomy is defensible: CIS Controls v8 for
technical controls, NIST CSF 2.0 functions for grouping, plus a CPS sovereignty
extension for residency, jurisdiction and exit-rights controls neither covers.

Idempotent — safe to re-run as the taxonomy grows.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.taxonomy.models import CanonicalControl, CanonicalDomain

DOMAINS = [
    ("IAM", "Identity and access management", "PROTECT", 1),
    ("DATA", "Data protection and classification", "PROTECT", 2),
    ("SOV", "Sovereignty and jurisdiction", "GOVERN", 3),
    ("NET", "Network and infrastructure", "PROTECT", 4),
    ("GOV", "Cloud governance", "GOVERN", 5),
    ("OPS", "Operations and resilience", "RECOVER", 6),
    ("AI", "AI governance", "GOVERN", 7),
    ("END", "Endpoint security", "PROTECT", 8),
    ("SEC", "Security operations", "DETECT", 9),
]

# (code, name, description, cis_ref, nist_ref, is_api_observable)
CONTROLS = [
    # --- Identity ---------------------------------------------------------
    (
        "IAM-001",
        "Multi-factor authentication enforced for all users",
        "Every interactive user account is protected by MFA.",
        "6.3",
        "PR.AA-03",
        True,
    ),
    (
        "IAM-002",
        "Phishing-resistant authentication for privileged accounts",
        "Administrators use FIDO2, Windows Hello or certificate-based methods.",
        "6.4",
        "PR.AA-03",
        True,
    ),
    (
        "IAM-003",
        "Conditional Access policies enforced, not report-only",
        "Access policies actively block; report-only policies protect nothing.",
        "6.7",
        "PR.AA-05",
        True,
    ),
    (
        "IAM-004",
        "Privileged role assignments minimised",
        "The number of standing highly privileged accounts is kept small.",
        "5.4",
        "PR.AA-05",
        True,
    ),
    ("IAM-005", "Privileged access reviewed periodically", "", "5.1", "PR.AA-05", True),
    (
        "IAM-006",
        "Administrator sign-in geography within expected jurisdictions",
        "Where administrators are physically located when they hold the keys.",
        "",
        "PR.AA-05",
        True,
    ),
    (
        "IAM-007",
        "Strong authentication methods available in the tenant",
        "Coverage describes who enrolled; the methods policy decides what they may "
        "enrol in. 100% coverage on SMS alone is not a strong posture.",
        "6.4",
        "PR.AA-03",
        True,
    ),
    (
        "IAM-008",
        "Password policy and protection configured",
        "Expiry, lockout thresholds and banned-password protection, on-premises included.",
        "5.2",
        "PR.AA-01",
        True,
    ),
    (
        "IAM-009",
        "Default user permissions restricted",
        "Whether an ordinary user can register applications, create tenants or read "
        "the whole directory without asking anyone.",
        "6.8",
        "PR.AA-05",
        True,
    ),
    ("IAM-010", "Legacy authentication protocols blocked", "", "4.8", "PR.PS-01", True),
    (
        "IAM-011",
        "Named locations defined for access control",
        "",
        "",
        "PR.AA-05",
        True,
    ),
    ("IAM-012", "Guest and external account access governed", "", "6.2", "PR.AA-01", True),
    ("IAM-013", "Cross-tenant access trust explicitly configured", "", "", "PR.AA-05", True),
    (
        "IAM-014",
        "Application consent governed",
        "Whether users may consent to third-party applications reading their mail and "
        "files, and whether a governed request workflow exists if they may not.",
        "6.8",
        "PR.AA-05",
        True,
    ),
    (
        "IAM-015",
        "Application credentials rotated and time-bounded",
        "Expired secrets are an outage; never-expiring ones are a standing risk.",
        "5.2",
        "PR.AA-01",
        True,
    ),
    (
        "IAM-016",
        "Third-party OAuth access inventoried",
        "Delegated grants holding mail, file or directory access.",
        "",
        "GV.SC-04",
        True,
    ),
    (
        "IAM-017",
        "Standing privilege minimised through eligible assignment",
        "Privilege that must be deliberately activated leaves a far smaller standing "
        "attack surface than permanent assignment.",
        "5.4",
        "PR.AA-05",
        True,
    ),
    (
        "IAM-018",
        "Identity risk detected and remediated",
        "",
        "",
        "DE.CM-01",
        True,
    ),
    (
        "IAM-019",
        "Device registration and compliance governed",
        "",
        "1.1",
        "ID.AM-01",
        True,
    ),
    ("IAM-020", "Federation and identity provider trust documented", "", "", "ID.AM-06", True),
    ("IAM-030", "Cloud RBAC follows least privilege", "", "6.8", "PR.AA-05", True),
    (
        "IAM-031",
        "Access granted through groups, not direct assignment",
        "",
        "6.8",
        "PR.AA-05",
        True,
    ),
    # --- Data -------------------------------------------------------------
    ("DATA-001", "Tenant data location known and recorded", "", "", "ID.AM-07", True),
    ("DATA-010", "Resource residency matches stated commitments", "", "3.1", "ID.AM-07", True),
    ("DATA-011", "Cross-border replication identified and authorised", "", "3.1", "ID.AM-07", True),
    ("DATA-020", "Data encrypted at rest", "", "3.11", "PR.DS-01", True),
    (
        "DATA-021",
        "Encryption keys under appropriate control",
        "Customer-managed versus platform-managed keys.",
        "3.11",
        "PR.DS-01",
        True,
    ),
    ("DATA-030", "Sensitivity classification scheme exists", "", "3.7", "ID.AM-05", True),
    (
        "DATA-031",
        "Classification labels published to users",
        "Labels that exist but are never published reach nobody.",
        "3.7",
        "ID.AM-05",
        True,
    ),
    ("DATA-032", "Data loss prevention policies enforced", "", "3.13", "PR.DS-05", True),
    (
        "DATA-033",
        "Retention and records management in force",
        "Retention labels authored but never published retain nothing.",
        "3.4",
        "PR.DS-01",
        True,
    ),
    (
        "DATA-034",
        "Information barriers segregate groups that must not communicate",
        "Required in regulated sectors — investment banking, legal conflict walls.",
        "",
        "PR.AA-05",
        True,
    ),
    (
        "DATA-035",
        "Communication compliance monitoring in place",
        "",
        "",
        "DE.CM-03",
        True,
    ),
    (
        "DATA-036",
        "Insider risk management configured",
        "",
        "",
        "DE.CM-03",
        True,
    ),
    # --- Sovereignty (CPS extension) --------------------------------------
    ("SOV-001", "Tenant registered country and data location recorded", "", "", "GV.OC-03", True),
    (
        "SOV-002",
        "Preferred data location configured where multi-geo applies",
        "",
        "",
        "GV.OC-03",
        True,
    ),
    (
        "SOV-003",
        "Workload hosting regions within acceptable jurisdictions",
        "",
        "",
        "GV.OC-03",
        True,
    ),
    ("SOV-004", "No unauthorised cross-border data replication", "", "", "GV.OC-03", True),
    ("SOV-006", "Identity authority jurisdiction understood", "", "", "GV.OC-03", True),
    ("SOV-007", "Backup and disaster recovery data residency controlled", "", "", "GV.OC-03", True),
    ("SOV-009", "Third-party and cross-tenant data access inventoried", "", "", "GV.SC-04", True),
    (
        "SOV-010",
        "Privileged access exercised from expected jurisdictions",
        "",
        "",
        "GV.OC-03",
        True,
    ),
    (
        "SOV-012",
        "Encryption keys held under the customer's legal control",
        "",
        "",
        "GV.OC-03",
        True,
    ),
    # BUILD_PLAN §1.2 — the honest limit. These live in contracts and corporate
    # records, and no API has them.
    ("SOV-020", "Contractual exit rights and notice period established", "", "", "GV.SC-05", False),
    ("SOV-021", "Data processing agreement signed with each processor", "", "", "GV.SC-05", False),
    ("SOV-022", "Sub-processor list obtained and reviewed", "", "", "GV.SC-04", False),
    ("SOV-023", "Data protection impact assessment performed", "", "", "GV.RM-01", False),
    (
        "SOV-024",
        "Registration with the national data protection regulator",
        "",
        "",
        "GV.OC-03",
        False,
    ),
    ("SOV-025", "Data protection officer designated", "", "", "GV.RR-02", False),
    ("SOV-026", "Legal entity and data controller designation recorded", "", "", "GV.OC-02", False),
    ("SOV-027", "Business continuity covers cloud provider withdrawal", "", "", "RC.RP-01", False),
    (
        "SOV-030",
        "Provider access to customer content requires customer approval",
        "Customer Lockbox: a Microsoft engineer cannot open customer content without an "
        "explicit approval from the organisation.",
        "",
        "GV.SC-07",
        True,
    ),
    (
        "SOV-031",
        "Partner and service-provider administrative access controlled",
        "Who outside the organisation holds administrative keys, and through which mechanism.",
        "6.8",
        "GV.SC-07",
        True,
    ),
    (
        "SOV-032",
        "Cross-border transfer basis and safeguards documented",
        "",
        "",
        "GV.OC-03",
        False,
    ),
    (
        "SOV-033",
        "Foreign legal reach over providers assessed",
        "Whether the provider's home jurisdiction can compel disclosure, and whether the "
        "organisation has knowingly accepted that exposure.",
        "",
        "GV.RM-03",
        False,
    ),
    ("SOV-034", "Data export and exit capability tested", "", "", "RC.RP-01", False),
    (
        "SOV-035",
        "Emergency access held under the organisation's own jurisdiction",
        "",
        "5.4",
        "PR.AA-05",
        False,
    ),
    # --- Network ----------------------------------------------------------
    ("NET-001", "Network topology deliberately designed", "", "12.2", "PR.IR-01", True),
    ("NET-002", "Management ports not exposed to the internet", "", "4.4", "PR.IR-01", True),
    ("NET-003", "Private connectivity used for sensitive data paths", "", "3.10", "PR.DS-02", True),
    ("NET-004", "Network security rules avoid any-any permits", "", "4.4", "PR.IR-01", True),
    (
        "NET-010",
        "Web applications protected by a WAF in prevention mode",
        "",
        "13.10",
        "PR.IR-01",
        True,
    ),
    (
        "NET-011",
        "Firewall threat intelligence and intrusion prevention enforced",
        "Detection that only alerts leaves a known-malicious connection open.",
        "13.3",
        "DE.CM-01",
        True,
    ),
    ("NET-012", "Public endpoints protected against DDoS", "", "", "PR.IR-03", True),
    ("NET-013", "Network security devices log centrally", "", "8.2", "DE.CM-01", True),
    ("NET-014", "Egress traffic routed through inspection", "", "13.4", "PR.IR-01", True),
    # --- Governance -------------------------------------------------------
    ("GOV-001", "Management group hierarchy provides governance scope", "", "", "GV.PO-01", True),
    ("GOV-002", "Policy assigned at appropriate scopes", "", "", "GV.PO-01", True),
    ("GOV-003", "Policy assignments actually enforce, not merely audit", "", "", "GV.PO-02", True),
    ("GOV-004", "Custom policy definitions are assigned, not orphaned", "", "", "GV.PO-02", True),
    ("GOV-010", "Resource changes controlled by locks or pipeline", "", "", "PR.PS-01", True),
    # --- Operations -------------------------------------------------------
    ("OPS-001", "Cloud estate inventory complete", "", "1.1", "ID.AM-01", True),
    ("OPS-002", "Subscriptions organised under governance scopes", "", "1.1", "ID.AM-01", True),
    ("OPS-010", "Licence entitlement matches deployment", "", "", "ID.AM-08", True),
    (
        "OPS-011",
        "Workload credentials use certificates or managed identity",
        "Secrets are copy-pasteable and end up in scripts; certificates are not.",
        "5.2",
        "PR.AA-01",
        True,
    ),
    (
        "OPS-012",
        "Device inventory current, with stale records removed",
        "A stale device record remains a valid identity.",
        "1.1",
        "ID.AM-01",
        True,
    ),
    ("OPS-020", "Diagnostic logging enabled and centralised", "", "8.2", "DE.AE-03", True),
    (
        "OPS-021",
        "Data lifecycle policy applied to collaboration workloads",
        "",
        "3.4",
        "PR.DS-01",
        True,
    ),
    (
        "OPS-022",
        "Unified audit logging enabled and retained",
        "If this was off, the evidence for any past incident does not exist and cannot "
        "be recovered retrospectively.",
        "8.2",
        "DE.AE-03",
        True,
    ),
    ("OPS-023", "eDiscovery capability established", "", "", "RS.AN-03", True),
    ("OPS-024", "Compliance alerting configured", "", "8.11", "DE.AE-02", True),
    (
        "OPS-025",
        "Assessment coverage recorded, including what could not be collected",
        "A section omitted because no API exposes it must never read as assessed and "
        "clean (BUILD_PLAN §13.6).",
        "",
        "GV.OV-03",
        True,
    ),
    ("OPS-030", "Backup coverage complete for protected workloads", "", "11.2", "PR.DS-11", True),
    ("OPS-031", "Incident response plan tested", "", "17.4", "RS.MA-01", False),
    ("OPS-032", "Security awareness training completed", "", "14.1", "PR.AT-01", False),
    ("OPS-040", "Cloud spend free of identifiable waste", "", "", "GV.RM-07", True),
    # --- Endpoint security --------------------------------------------------
    (
        "END-001",
        "Device compliance policies defined for every platform in use",
        "A platform without a compliance policy has no definition of a healthy device.",
        "4.1",
        "PR.PS-01",
        True,
    ),
    (
        "END-002",
        "Access requires a compliant, managed device",
        "Compliance that nothing enforces is a report, not a control.",
        "4.1",
        "PR.AA-05",
        True,
    ),
    ("END-003", "Device storage encrypted", "", "3.6", "PR.DS-01", True),
    ("END-004", "Anti-malware and EDR deployed and enforced", "", "10.1", "DE.CM-09", True),
    (
        "END-005",
        "Attack surface reduction and application control applied",
        "",
        "2.7",
        "PR.PS-05",
        True,
    ),
    ("END-006", "Local administrator credentials managed and rotated", "", "5.2", "PR.AA-01", True),
    ("END-007", "Operating system updates enforced", "", "7.3", "PR.PS-02", True),
    ("END-008", "Organisational data protected in mobile apps", "", "3.12", "PR.DS-01", True),
    ("END-009", "Device enrolment governed", "", "1.1", "ID.AM-01", True),
    # --- Security operations ----------------------------------------------
    ("SEC-001", "Security posture measured and tracked", "", "", "ID.RA-01", True),
    ("SEC-002", "Security incidents triaged promptly", "", "17.4", "RS.MA-02", True),
    ("SEC-003", "Identity threat detection deployed and healthy", "", "13.1", "DE.CM-03", True),
    ("SEC-004", "Email threat protection configured", "", "9.7", "DE.CM-09", True),
    (
        "SEC-005",
        "Email sender authentication published and enforced",
        "SPF, DKIM and DMARC decide whether the organisation's domains can be spoofed.",
        "9.5",
        "PR.DS-02",
        True,
    ),
    ("SEC-006", "Security events collected in a SIEM", "", "8.9", "DE.AE-02", True),
    ("SEC-007", "Cloud workload protection enabled", "", "10.1", "DE.CM-09", True),
    # --- AI ---------------------------------------------------------------
    ("AI-001", "AI service entitlement and assignment understood", "", "", "GV.OC-01", True),
    ("AI-002", "AI inference and processing location known", "", "", "GV.OC-03", True),
    ("AI-003", "AI agents and their knowledge sources inventoried", "", "", "ID.AM-01", True),
    (
        "AI-004",
        "Content grounding sources appropriately permissioned",
        "Copilot surfaces whatever the user can already reach; over-permissioned "
        "content becomes an AI exposure.",
        "3.3",
        "PR.DS-01",
        True,
    ),
]


class Command(BaseCommand):
    help = "Seed canonical domains and controls (CIS v8 + NIST CSF 2.0 + CPS sovereignty)."

    @transaction.atomic
    def handle(self, *args, **options):
        for code, name, nist_function, order in DOMAINS:
            CanonicalDomain.objects.update_or_create(
                code=code,
                defaults={"name": name, "nist_function": nist_function, "order": order},
            )

        domains = {d.code: d for d in CanonicalDomain.objects.all()}
        created = updated = 0

        for code, name, description, cis, nist, observable in CONTROLS:
            domain = domains[code.split("-")[0]]
            _, was_created = CanonicalControl.objects.update_or_create(
                code=code,
                defaults={
                    "domain": domain,
                    "name": name,
                    "description": description,
                    "cis_ref": cis,
                    "nist_csf_ref": nist,
                    "is_api_observable": observable,
                },
            )
            created += was_created
            updated += not was_created

        assertion_only = sum(1 for c in CONTROLS if not c[5])
        self.stdout.write(
            self.style.SUCCESS(
                f"Taxonomy seeded: {len(DOMAINS)} domains, {created} controls created, "
                f"{updated} updated."
            )
        )
        self.stdout.write(
            f"  {assertion_only} of {len(CONTROLS)} controls are not API-observable "
            f"and require a consultant assertion."
        )
