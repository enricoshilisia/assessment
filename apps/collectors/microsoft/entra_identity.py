"""Entra identity and access collectors. BUILD_PLAN §6.2."""

from collections import Counter
from datetime import UTC, datetime, timedelta

from django.conf import settings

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


@register_collector
class MfaCoverageCollector(GraphCollector):
    key = "entra.mfa_coverage"
    display_name = "MFA enrolment coverage"
    endpoint = "/reports/authenticationMethods/userRegistrationDetails"
    required_scopes = ["AuditLog.Read.All", "UserAuthenticationMethod.Read.All"]
    answers = ["IAM-001", "IAM-002"]

    def collect(self, client, tenant):
        total = capable = passwordless = phishing_resistant = 0
        admins_total = admins_capable = admins_phishing_resistant = 0

        for record in client.list("/reports/authenticationMethods/userRegistrationDetails"):
            total += 1
            is_capable = bool(record.get("isMfaCapable"))
            capable += is_capable
            passwordless += bool(record.get("isPasswordlessCapable"))
            # Phishing-resistant methods are the ones that survive a real
            # adversary-in-the-middle attack; SMS and voice do not.
            methods = set(record.get("methodsRegistered") or [])
            is_phishing_resistant = bool(
                methods
                & {
                    "passKeyDeviceBound",
                    "windowsHelloForBusiness",
                    "fido2SecurityKey",
                    "x509Certificate",
                }
            )
            phishing_resistant += is_phishing_resistant
            if record.get("isAdmin"):
                admins_total += 1
                admins_capable += is_capable
                admins_phishing_resistant += is_phishing_resistant

        def pct(part, whole):
            return round(part / whole * 100, 1) if whole else 0.0

        return {
            "total_users": total,
            "mfa_capable": capable,
            "coverage_pct": pct(capable, total),
            "passwordless_capable": passwordless,
            "passwordless_pct": pct(passwordless, total),
            "phishing_resistant_capable": phishing_resistant,
            "phishing_resistant_pct": pct(phishing_resistant, total),
            "admin_count": admins_total,
            "admin_mfa_capable": admins_capable,
            # Admins without MFA is a different, sharper finding than overall
            # coverage, and the scoring rules treat it as such.
            "admin_coverage_pct": pct(admins_capable, admins_total),
            "admins_without_mfa": admins_total - admins_capable,
            "admin_phishing_resistant": admins_phishing_resistant,
            "admins_without_phishing_resistant": admins_total - admins_phishing_resistant,
        }


@register_collector
class ConditionalAccessCollector(GraphCollector):
    key = "entra.conditional_access"
    display_name = "Conditional Access posture"
    endpoint = "/identity/conditionalAccess/policies"
    required_scopes = ["Policy.Read.All"]
    answers = ["IAM-003", "IAM-010"]

    def collect(self, client, tenant):
        policies = list(client.list("/identity/conditionalAccess/policies"))
        try:
            strengths = list(client.list("/policies/authenticationStrengthPolicies"))
        except UnauthorisedError:
            raise
        except Exception:
            # Built-in strengths are recognised by ID regardless, so losing the
            # custom ones narrows the analysis rather than invalidating it.
            strengths = []
        return summarise_conditional_access(policies, strengths)


#: Built-in role template IDs for the roles Microsoft treats as privileged.
#: Conditional Access targets roles by template ID, so names cannot be used.
PRIVILEGED_ROLE_TEMPLATES = {
    "62e90394-69f5-4237-9190-012177145e10": "Global Administrator",
    "e8611ab8-c189-46e8-94e1-60213ab1f814": "Privileged Role Administrator",
    "7be44c8a-adaf-4e2a-84d6-ab2649e08a13": "Privileged Authentication Administrator",
    "194ae4cb-b126-40b2-bd5b-6091b380977d": "Security Administrator",
    "b1be1c3e-b65d-4f19-8427-f6fa0d97feb9": "Conditional Access Administrator",
    "29232cdf-9323-42fd-ade2-1d097af3e4de": "Exchange Administrator",
    "f28a1f50-f6e7-4571-818b-6a12f2af6b6c": "SharePoint Administrator",
    "fe930be7-5e62-47db-91af-98c3a49a38b1": "User Administrator",
    "9b895d92-2cd3-44c7-9d02-a6ac2d5ea5c3": "Application Administrator",
    "158c047a-c907-4556-b7ef-446551a6b5f7": "Cloud Application Administrator",
    "c4e39bd9-1100-46d3-8c65-fb160da0071f": "Authentication Administrator",
    "729827e3-9c14-49f7-bb1b-9608f156bbb8": "Helpdesk Administrator",
    "8ac3fc64-6eca-42ea-9e69-59f4c7b60eb2": "Hybrid Identity Administrator",
    "3a2c62db-5318-420d-8d74-23affee5d9d5": "Intune Administrator",
    "b0f54661-2d74-4c50-afa3-1ec803f12efe": "Billing Administrator",
}
GLOBAL_ADMINISTRATOR = "62e90394-69f5-4237-9190-012177145e10"

#: The built-in "Phishing-resistant MFA" authentication strength.
PHISHING_RESISTANT_STRENGTH = "00000000-0000-0000-0000-000000000004"
#: Method combinations that survive adversary-in-the-middle phishing.
PHISHING_RESISTANT_COMBINATIONS = {"windowsHelloForBusiness", "fido2", "x509CertificateMultiFactor"}


def summarise_conditional_access(policies: list[dict], strengths: list[dict]) -> dict:
    """Reduce raw policies to the facts scoring rules test.

    Only enabled policies count towards a capability flag. A report-only policy
    shows intent; it protects nothing, and the flags must not imply otherwise.
    """
    phishing_resistant_strengths = {PHISHING_RESISTANT_STRENGTH}
    for strength in strengths:
        combinations = set(strength.get("allowedCombinations") or [])
        if combinations and combinations <= PHISHING_RESISTANT_COMBINATIONS:
            phishing_resistant_strengths.add(strength.get("id"))

    entries, enabled, report_only = [], 0, 0
    flags = dict.fromkeys(
        [
            "blocks_legacy_auth",
            "requires_mfa_all_users",
            "blocks_device_code_flow",
            "blocks_authentication_transfer",
            "protects_security_info_registration",
            "requires_mfa_for_device_registration",
            "user_risk_policy",
            "sign_in_risk_policy",
            "requires_compliant_device",
            "privileged_sign_in_frequency",
        ],
        False,
    )
    phishing_resistant_roles: set[str] = set()

    for policy in policies:
        state = policy.get("state")
        conditions = policy.get("conditions") or {}
        grant = policy.get("grantControls") or {}
        session = policy.get("sessionControls") or {}
        built_in = set(grant.get("builtInControls") or [])
        users = conditions.get("users") or {}
        apps = conditions.get("applications") or {}
        strength_id = (grant.get("authenticationStrength") or {}).get("id")
        transfer = str((conditions.get("authenticationFlows") or {}).get("transferMethods") or "")
        user_actions = set(apps.get("includeUserActions") or [])
        roles = set(users.get("includeRoles") or [])
        all_users = "All" in (users.get("includeUsers") or [])
        frequency = session.get("signInFrequency") or {}

        requires_mfa = "mfa" in built_in or bool(strength_id)
        blocks = "block" in built_in
        # Any grant other than a block still makes the user prove something.
        challenges = requires_mfa or bool(built_in - {"block"})

        entry = {
            "name": policy.get("displayName"),
            "state": state,
            "targets_all_users": all_users,
            "targets_all_apps": "All" in (apps.get("includeApplications") or []),
            "requires_mfa": requires_mfa,
            "blocks": blocks,
            "client_app_types": conditions.get("clientAppTypes") or [],
            "authentication_strength": strength_id or "",
            "requires_phishing_resistant": strength_id in phishing_resistant_strengths,
            "include_roles": sorted(PRIVILEGED_ROLE_TEMPLATES.get(r, r) for r in roles),
            "excluded_users": len(users.get("excludeUsers") or []),
            "excluded_groups": len(users.get("excludeGroups") or []),
            "user_risk_levels": conditions.get("userRiskLevels") or [],
            "sign_in_risk_levels": conditions.get("signInRiskLevels") or [],
            "transfer_methods": transfer,
            "user_actions": sorted(user_actions),
        }
        entries.append(entry)

        if state == "enabledForReportingButNotEnforced":
            report_only += 1
            continue
        if state != "enabled":
            continue
        enabled += 1

        if blocks and {"exchangeActiveSync", "other"} & set(entry["client_app_types"]):
            flags["blocks_legacy_auth"] = True
        if requires_mfa and all_users and entry["targets_all_apps"]:
            flags["requires_mfa_all_users"] = True
        if blocks and "deviceCodeFlow" in transfer:
            flags["blocks_device_code_flow"] = True
        if blocks and "authenticationTransfer" in transfer:
            flags["blocks_authentication_transfer"] = True
        if "urn:user:registersecurityinfo" in user_actions and (challenges or blocks):
            flags["protects_security_info_registration"] = True
        if "urn:user:registerdevice" in user_actions and requires_mfa:
            flags["requires_mfa_for_device_registration"] = True
        if "high" in entry["user_risk_levels"] and (challenges or blocks):
            flags["user_risk_policy"] = True
        if "high" in entry["sign_in_risk_levels"] and (challenges or blocks):
            flags["sign_in_risk_policy"] = True
        if all_users and built_in & {"compliantDevice", "domainJoinedDevice"}:
            flags["requires_compliant_device"] = True
        if roles & PRIVILEGED_ROLE_TEMPLATES.keys():
            if entry["requires_phishing_resistant"]:
                phishing_resistant_roles |= roles & PRIVILEGED_ROLE_TEMPLATES.keys()
            if frequency.get("isEnabled"):
                flags["privileged_sign_in_frequency"] = True

    return {
        "policy_count": len(entries),
        "enabled_count": enabled,
        "report_only_count": report_only,
        # A tenant with policies that are all report-only is not protected,
        # and that distinction is invisible in a raw policy count.
        "has_enforced_policies": enabled > 0,
        **flags,
        "privileged_role_count": len(PRIVILEGED_ROLE_TEMPLATES),
        "privileged_roles_phishing_resistant": len(phishing_resistant_roles),
        "global_admin_phishing_resistant": GLOBAL_ADMINISTRATOR in phishing_resistant_roles,
        "privileged_roles_without_phishing_resistant": sorted(
            name
            for role_id, name in PRIVILEGED_ROLE_TEMPLATES.items()
            if role_id not in phishing_resistant_roles
        ),
        "policies": entries,
    }


@register_collector
class GuestAccountsCollector(GraphCollector):
    key = "entra.guest_accounts"
    display_name = "Guest accounts by origin domain"
    endpoint = "/users?$filter=userType eq 'Guest'"
    required_scopes = ["User.Read.All"]
    answers = ["IAM-012", "SOV-009"]

    def collect(self, client, tenant):
        domains, guests, stale, inactive, disabled = Counter(), 0, 0, 0, 0
        cutoff = datetime.now(UTC) - timedelta(days=90)
        for user in client.list(
            "/users",
            params={
                "$filter": "userType eq 'Guest'",
                "$select": "id,userPrincipalName,mail,accountEnabled,signInActivity,createdDateTime",
            },
        ):
            guests += 1
            # A guest UPN is mangled (user_domain.com#EXT#@tenant.onmicrosoft.com),
            # so the origin domain has to be recovered from the mail attribute
            # or the pre-#EXT# portion.
            source = user.get("mail") or user.get("userPrincipalName") or ""
            if "#EXT#" in source:
                source = source.split("#EXT#")[0].replace("_", "@", 1)
            if "@" in source:
                domains[source.rsplit("@", 1)[1].lower()] += 1
            activity = user.get("signInActivity") or {}
            last = _parse(activity.get("lastSignInDateTime"))
            if last is None:
                stale += 1
            # A never-signed-in guest counts as inactive only once the invitation
            # itself is old; a guest invited yesterday is not a hygiene problem.
            if (last or _parse(user.get("createdDateTime")) or cutoff) < cutoff:
                inactive += 1
            disabled += user.get("accountEnabled") is False

        return {
            "guest_count": guests,
            "distinct_origin_domains": len(domains),
            "never_signed_in": stale,
            "inactive_90_days": inactive,
            "inactive_pct": round(inactive / guests * 100, 1) if guests else 0.0,
            "disabled_count": disabled,
            "top_origin_domains": [{"domain": d, "count": n} for d, n in domains.most_common(20)],
        }


@register_collector
class PrivilegedSignInGeographyCollector(GraphCollector):
    """Where are your administrators when they hold your keys? (BUILD_PLAN §6.2)

    A core sovereignty question no questionnaire answers honestly, and one the
    sign-in logs answer definitively.
    """

    key = "entra.privileged_signin_geo"
    display_name = "Administrator sign-in geography"
    endpoint = "/auditLogs/signIns"
    required_scopes = ["AuditLog.Read.All", "Directory.Read.All"]
    answers = ["SOV-010", "IAM-006"]
    is_optional = True  # Requires Entra ID P1; absent on many tenants.

    #: One filtered sign-in query per administrator, and the sign-in logs are
    #: among the slowest endpoints Graph exposes. Against a real bank tenant
    #: 25 admins took 277 seconds — 98% of the entire run. The geographic
    #: question ("are administrators signing in from where we expect?") is
    #: answered perfectly well by a sample, so this is bounded and configurable.
    DEFAULT_MAX_ADMINS = 10

    def collect(self, client, tenant):
        # Resolve privileged principals first so the sign-in scan can be filtered
        # down rather than paging the entire tenant's sign-in history.
        privileged_upns: set[str] = set()
        for role in client.list("/directoryRoles"):
            if role.get("displayName") not in {
                "Global Administrator",
                "Privileged Role Administrator",
                "Security Administrator",
                "User Administrator",
            }:
                continue
            for member in client.list(f"/directoryRoles/{role['id']}/members"):
                if upn := member.get("userPrincipalName"):
                    privileged_upns.add(upn.lower())

        if not privileged_upns:
            return {"privileged_users": 0, "sign_ins_examined": 0, "countries": []}

        countries, examined, foreign = Counter(), 0, 0
        home_country = (tenant.customer.country.iso2 or "").upper()

        max_admins = getattr(settings, "PRIVILEGED_SIGNIN_SCAN_USERS", self.DEFAULT_MAX_ADMINS)
        # Sorted so the sample is deterministic: an unstable sample would make
        # two runs disagree for no reason a consultant could explain.
        sampled = sorted(privileged_upns)[:max_admins]

        for upn in sampled:
            for sign_in in client.list(
                "/auditLogs/signIns",
                params={
                    "$filter": f"userPrincipalName eq '{upn}'",
                    "$top": "50",
                    "$select": "userPrincipalName,createdDateTime,location,status",
                },
                max_pages=1,
            ):
                examined += 1
                country = ((sign_in.get("location") or {}).get("countryOrRegion") or "").upper()
                if country:
                    countries[country] += 1
                    if home_country and country != home_country:
                        foreign += 1

        return {
            "privileged_users": len(privileged_upns),
            "privileged_users_sampled": len(sampled),
            # Stated so a finding drawn from this never implies full coverage.
            "is_sample": len(sampled) < len(privileged_upns),
            "sign_ins_examined": examined,
            "home_country": home_country,
            "foreign_sign_ins": foreign,
            "foreign_sign_in_pct": round(foreign / examined * 100, 1) if examined else 0,
            "distinct_countries": len(countries),
            "countries": [{"country": c, "count": n} for c, n in countries.most_common()],
        }


@register_collector
class CrossTenantAccessCollector(GraphCollector):
    key = "entra.cross_tenant_access"
    display_name = "Cross-tenant access policy"
    endpoint = "/policies/crossTenantAccessPolicy"
    required_scopes = ["Policy.Read.All"]
    answers = ["SOV-009", "IAM-013"]

    def collect(self, client, tenant):
        default = client.get("/policies/crossTenantAccessPolicy/default")
        partners = list(client.list("/policies/crossTenantAccessPolicy/partners"))

        inbound = default.get("b2bCollaborationInbound") or {}
        outbound = default.get("b2bCollaborationOutbound") or {}

        def targets(block):
            users = (block.get("usersAndGroups") or {}).get("accessType")
            apps = (block.get("applications") or {}).get("accessType")
            return {"users_and_groups": users, "applications": apps}

        return {
            "inbound_default": targets(inbound),
            "outbound_default": targets(outbound),
            "inbound_trusts_mfa": bool((default.get("inboundTrust") or {}).get("isMfaAccepted")),
            "partner_count": len(partners),
            # Service providers are CSP/GDAP partners: organisations outside
            # this one that hold delegated administrative access.
            "service_provider_count": sum(1 for p in partners if p.get("isServiceProvider")),
            "partners": [
                {"tenant_id": p.get("tenantId"), "is_service_provider": p.get("isServiceProvider")}
                for p in partners
            ],
        }
