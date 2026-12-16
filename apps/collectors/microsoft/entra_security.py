"""Entra security configuration. BUILD_PLAN §6.2, extended.

The identity collectors in ``entra_identity.py`` answer "who is protected".
These answer "how is the directory configured" — the policy surface that
decides what is possible in the tenant at all, and which a posture assessment
lives or dies on.

Several of these need a licence tier the tenant may not hold (Identity
Protection and access reviews are Entra ID P2). Those are marked optional and
degrade to a recorded skip rather than failing the run, per §7.
"""

import json
from collections import Counter
from datetime import UTC, datetime, timedelta

from apps.collectors.base import UnauthorisedError
from apps.collectors.registry import register_collector

from .base import GraphCollector
from .entra_identity import PRIVILEGED_ROLE_TEMPLATES


def _parse(dt: str | None):
    if not dt:
        return None
    try:
        return datetime.fromisoformat(dt.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


# --------------------------------------------------------------------------
# Authentication methods
# --------------------------------------------------------------------------


@register_collector
class AuthenticationMethodsPolicyCollector(GraphCollector):
    """Which authentication methods the tenant permits at all.

    Coverage figures describe who has enrolled; this describes what they are
    allowed to enrol in. A tenant with 100% MFA coverage on SMS alone is not
    protected against a determined adversary.
    """

    key = "entra.auth_methods_policy"
    display_name = "Authentication methods policy"
    endpoint = "/policies/authenticationMethodsPolicy"
    required_scopes = ["Policy.Read.All"]
    answers = ["IAM-002", "IAM-007"]

    #: Methods that survive adversary-in-the-middle phishing.
    PHISHING_RESISTANT = {"fido2", "x509Certificate", "windowsHelloForBusiness"}
    #: Methods interceptable by SIM swap or interception.
    WEAK = {"sms", "voice", "email"}

    def collect(self, client, tenant):
        policy = client.get("/policies/authenticationMethodsPolicy")
        configurations = policy.get("authenticationMethodConfigurations") or []

        methods = []
        for config in configurations:
            method_id = config.get("id")
            state = config.get("state")
            methods.append(
                {
                    "method": method_id,
                    "state": state,
                    "is_enabled": state == "enabled",
                    "is_phishing_resistant": method_id in self.PHISHING_RESISTANT,
                    "is_weak": method_id in self.WEAK,
                    "included_targets": len(config.get("includeTargets") or []),
                }
            )

        enabled = [m for m in methods if m["is_enabled"]]
        registration = policy.get("registrationEnforcement") or {}
        campaign = registration.get("authenticationMethodsRegistrationCampaign") or {}
        by_id = {c.get("id"): c for c in configurations}
        fido2 = by_id.get("fido2") or {}
        tap = by_id.get("temporaryAccessPass") or {}
        features = (by_id.get("microsoftAuthenticator") or {}).get("featureSettings") or {}
        context_states = [
            (features.get(name) or {}).get("state")
            for name in (
                "displayAppInformationRequiredState",
                "displayLocationInformationRequiredState",
            )
        ]

        return {
            "method_count": len(methods),
            "enabled_count": len(enabled),
            "phishing_resistant_enabled": sum(1 for m in enabled if m["is_phishing_resistant"]),
            "weak_methods_enabled": sum(1 for m in enabled if m["is_weak"]),
            # A tenant offering only SMS and voice cannot reach a strong posture
            # however many users enrol.
            "has_phishing_resistant_option": any(m["is_phishing_resistant"] for m in enabled),
            "sms_enabled": any(m["method"] == "sms" and m["is_enabled"] for m in methods),
            "voice_enabled": any(m["method"] == "voice" and m["is_enabled"] for m in methods),
            "fido2_enabled": any(m["method"] == "fido2" and m["is_enabled"] for m in methods),
            "temporary_access_pass_enabled": any(
                m["method"] == "temporaryAccessPass" and m["is_enabled"] for m in methods
            ),
            "fido2_attestation_enforced": bool(fido2.get("isAttestationEnforced")),
            "tap_single_use": bool(tap.get("isUsableOnce")),
            # "default" is Microsoft-managed, currently on, but can change under
            # the tenant; only an explicit "enabled" is a decision the tenant made.
            "authenticator_context_disabled": "disabled" in context_states,
            "authenticator_context_explicit": all(s == "enabled" for s in context_states),
            # Null means the tenant never had legacy per-user MFA/SSPR policies.
            "policy_migration_state": policy.get("policyMigrationState") or "notApplicable",
            "registration_campaign_state": campaign.get("state"),
            "policy_version": policy.get("policyVersion"),
            "methods": methods,
        }


@register_collector
class SecurityDefaultsCollector(GraphCollector):
    key = "entra.security_defaults"
    display_name = "Security defaults"
    endpoint = "/policies/identitySecurityDefaultsEnforcementPolicy"
    required_scopes = ["Policy.Read.All"]
    answers = ["IAM-003"]

    def collect(self, client, tenant):
        policy = client.get("/policies/identitySecurityDefaultsEnforcementPolicy")
        enabled = bool(policy.get("isEnabled"))
        return {
            "is_enabled": enabled,
            # Security defaults and Conditional Access are mutually exclusive.
            # Neither being present is the gap worth reporting.
            "note": (
                "Security defaults are on, so Conditional Access is not in use."
                if enabled
                else "Security defaults are off — Conditional Access must carry the posture."
            ),
        }


# --------------------------------------------------------------------------
# Password policy
# --------------------------------------------------------------------------


@register_collector
class PasswordPolicyCollector(GraphCollector):
    """Password expiry, lockout and banned-password configuration."""

    key = "entra.password_policy"
    display_name = "Password policy and protection"
    endpoint = "/domains, /settings"
    required_scopes = ["Domain.Read.All", "Directory.Read.All"]
    answers = ["IAM-008"]

    def collect(self, client, tenant):
        domains = list(client.list("/domains"))
        expiry = []
        for domain in domains:
            validity = domain.get("passwordValidityPeriodInDays")
            expiry.append(
                {
                    "domain": domain.get("id"),
                    "password_validity_days": validity,
                    # 2147483647 is Entra's sentinel for "never expires", which is
                    # current NIST guidance rather than a misconfiguration.
                    "never_expires": validity in (2147483647, None),
                    "notification_days": domain.get("passwordNotificationWindowInDays"),
                }
            )

        protection = {}
        try:
            # Password protection lives in directory settings, which are only
            # present once someone has customised them.
            settings = list(client.list("/settings", beta=True))
            for setting in settings:
                if "Password Rule Settings" not in str(setting.get("displayName", "")):
                    continue
                for value in setting.get("values") or []:
                    protection[value.get("name")] = value.get("value")
        except Exception:
            protection = {}

        def flag(name, default="not configured"):
            return protection.get(name, default)

        def number(name, default):
            try:
                return int(protection.get(name, default))
            except (TypeError, ValueError):
                return default

        return {
            "domain_count": len(domains),
            "domains_with_expiry": sum(1 for d in expiry if not d["never_expires"]),
            "domains_never_expire": sum(1 for d in expiry if d["never_expires"]),
            "lockout_threshold": flag("LockoutThreshold"),
            "lockout_duration_seconds": flag("LockoutDurationInSeconds"),
            # Entra applies 10 attempts and 60 seconds when nothing is customised,
            # so an absent setting is the default, not a gap.
            "lockout_threshold_effective": number("LockoutThreshold", 10),
            "lockout_duration_effective": number("LockoutDurationInSeconds", 60),
            "banned_password_list_configured": bool(protection.get("BannedPasswordList")),
            "on_premises_protection_enabled": str(
                flag("EnableBannedPasswordCheckOnPremises", "false")
            ).lower()
            == "true",
            "protection_mode": flag("BannedPasswordCheckOnPremisesMode"),
            "custom_settings_present": bool(protection),
            "domains": expiry,
        }


# --------------------------------------------------------------------------
# Tenant-wide authorisation posture
# --------------------------------------------------------------------------


@register_collector
class AuthorizationPolicyCollector(GraphCollector):
    """What an ordinary user is permitted to do without asking anyone.

    Default user permissions are among the highest-leverage settings in a
    tenant and almost never reviewed: they decide whether any employee can
    consent to a third-party application reading their mail.
    """

    key = "entra.authorization_policy"
    display_name = "Default user permissions"
    endpoint = "/policies/authorizationPolicy"
    required_scopes = ["Policy.Read.All"]
    answers = ["IAM-009", "IAM-014"]

    #: Fixed role IDs Entra uses for the three guest directory access levels.
    GUEST_ACCESS_LEVELS = {
        "a0b1b346-4d3a-4e8b-98f8-753987be4970": "same_as_members",
        "10dae51f-b6af-4016-8d66-8c2a99b929b3": "limited",
        "2af84b1e-32c8-42b7-82bc-daa82404023b": "restricted",
    }

    def collect(self, client, tenant):
        policy = client.get("/policies/authorizationPolicy")
        defaults = policy.get("defaultUserRolePermissions") or {}
        consent_policies = defaults.get("permissionGrantPoliciesAssigned") or []

        # An empty assignment list means users cannot consent to applications.
        self_consent = [p for p in consent_policies if "managepermissiongrantsforself" in p.lower()]
        user_consent_allowed = bool(self_consent)
        if not self_consent:
            consent_mode = "none"
        elif all(p.lower().endswith("microsoft-user-default-low") for p in self_consent):
            # Verified publishers, low-impact permissions only: Microsoft's own
            # recommended setting, and not a gap.
            consent_mode = "low_impact"
        else:
            consent_mode = "broad"

        return {
            "allowed_to_create_apps": bool(defaults.get("allowedToCreateApps")),
            "allowed_to_create_security_groups": bool(
                defaults.get("allowedToCreateSecurityGroups")
            ),
            "allowed_to_create_tenants": bool(defaults.get("allowedToCreateTenants")),
            "allowed_to_read_other_users": bool(defaults.get("allowedToReadOtherUsers")),
            "user_consent_allowed": user_consent_allowed,
            "user_consent_mode": consent_mode,
            "consent_policies": consent_policies,
            "guest_user_role_id": policy.get("guestUserRoleId"),
            "guest_access_level": self.GUEST_ACCESS_LEVELS.get(
                policy.get("guestUserRoleId"), "unknown"
            ),
            "allow_invites_from": policy.get("allowInvitesFrom"),
            "block_msol_powershell": bool(policy.get("blockMsolPowerShell")),
            "allow_email_verified_users_to_join": bool(
                policy.get("allowEmailVerifiedUsersToJoinOrganization")
            ),
        }


@register_collector
class AdminConsentWorkflowCollector(GraphCollector):
    key = "entra.admin_consent_workflow"
    display_name = "Admin consent request workflow"
    endpoint = "/policies/adminConsentRequestPolicy"
    required_scopes = ["Policy.Read.All"]
    answers = ["IAM-014"]
    is_optional = True

    def collect(self, client, tenant):
        policy = client.get("/policies/adminConsentRequestPolicy")
        return {
            "is_enabled": bool(policy.get("isEnabled")),
            "reviewer_count": len(policy.get("reviewers") or []),
            "notify_reviewers": bool(policy.get("notifyReviewers")),
            "request_duration_days": policy.get("requestDurationInDays"),
            # Without a workflow, blocking user consent simply produces support
            # tickets and shadow IT rather than governed access.
            "note": (
                "A consent request workflow gives users a governed route when "
                "self-consent is blocked."
            ),
        }


@register_collector
class NamedLocationsCollector(GraphCollector):
    key = "entra.named_locations"
    display_name = "Named locations"
    endpoint = "/identity/conditionalAccess/namedLocations"
    required_scopes = ["Policy.Read.All"]
    answers = ["IAM-011"]

    def collect(self, client, tenant):
        locations = list(client.list("/identity/conditionalAccess/namedLocations"))
        countries, ip_ranges, trusted = [], [], 0
        for location in locations:
            kind = str(location.get("@odata.type", "")).rsplit(".", 1)[-1]
            entry = {
                "name": location.get("displayName"),
                "type": kind,
                "is_trusted": bool(location.get("isTrusted")),
            }
            if location.get("isTrusted"):
                trusted += 1
            if "country" in kind.lower():
                entry["countries"] = location.get("countriesAndRegions") or []
                countries.append(entry)
            else:
                entry["range_count"] = len(location.get("ipRanges") or [])
                ip_ranges.append(entry)

        return {
            "count": len(locations),
            "country_location_count": len(countries),
            "ip_location_count": len(ip_ranges),
            "trusted_count": trusted,
            "locations": countries + ip_ranges,
        }


# --------------------------------------------------------------------------
# Application and credential hygiene
# --------------------------------------------------------------------------


@register_collector
class ApplicationCredentialsCollector(GraphCollector):
    """Expiring and long-lived application credentials.

    An expired secret is an outage; a never-expiring one is a standing risk.
    Both are invisible until someone goes looking.
    """

    key = "entra.app_credentials"
    display_name = "Application credential hygiene"
    endpoint = "/applications"
    required_scopes = ["Application.Read.All"]
    answers = ["IAM-015", "OPS-011"]

    def collect(self, client, tenant):
        now = datetime.now(UTC)
        soon = now + timedelta(days=30)

        applications = []
        expired = expiring = long_lived = 0
        secret_count = certificate_count = 0

        for app in client.list(
            "/applications",
            params={
                "$select": "id,appId,displayName,signInAudience,passwordCredentials,keyCredentials"
            },
        ):
            secrets = app.get("passwordCredentials") or []
            certificates = app.get("keyCredentials") or []
            secret_count += len(secrets)
            certificate_count += len(certificates)

            app_expired = app_expiring = app_long = 0
            for credential in [*secrets, *certificates]:
                end = _parse(credential.get("endDateTime"))
                if end is None:
                    continue
                if end < now:
                    app_expired += 1
                elif end < soon:
                    app_expiring += 1
                # Anything beyond two years is effectively permanent.
                if (end - now).days > 730:
                    app_long += 1

            expired += app_expired
            expiring += app_expiring
            long_lived += app_long

            if app_expired or app_expiring or app_long:
                applications.append(
                    {
                        "name": app.get("displayName"),
                        "app_id": app.get("appId"),
                        "audience": app.get("signInAudience"),
                        "secrets": len(secrets),
                        "certificates": len(certificates),
                        "expired": app_expired,
                        "expiring_30d": app_expiring,
                        "long_lived": app_long,
                    }
                )

        return {
            "application_count": len(applications),
            "total_secrets": secret_count,
            "total_certificates": certificate_count,
            "expired_credentials": expired,
            "expiring_within_30_days": expiring,
            "credentials_over_two_years": long_lived,
            # Secrets are copy-pasteable and end up in scripts; certificates are
            # materially harder to exfiltrate casually.
            "prefers_secrets_over_certificates": secret_count > certificate_count,
            "applications": applications[:200],
        }


@register_collector
class OAuthGrantsCollector(GraphCollector):
    """Third-party applications holding delegated access to company data."""

    key = "entra.oauth_grants"
    display_name = "OAuth consent grants"
    endpoint = "/oauth2PermissionGrants"
    required_scopes = ["Directory.Read.All"]
    answers = ["IAM-016", "SOV-009"]

    #: Scopes that read or send user content rather than merely identifying them.
    HIGH_IMPACT = {
        "Mail.Read",
        "Mail.ReadWrite",
        "Mail.Send",
        "Files.Read.All",
        "Files.ReadWrite.All",
        "Sites.Read.All",
        "Sites.ReadWrite.All",
        "Directory.Read.All",
        "Directory.ReadWrite.All",
        "User.Read.All",
        "User.ReadWrite.All",
        "Chat.Read",
        "ChatMessage.Read",
    }

    def collect(self, client, tenant):
        grants = list(client.list("/oauth2PermissionGrants"))
        tenant_wide = 0
        high_impact_grants = []
        scope_counter = Counter()

        for grant in grants:
            scopes = [s for s in str(grant.get("scope") or "").split() if s]
            for scope in scopes:
                scope_counter[scope] += 1

            # AllPrincipals means it was consented for the whole organisation,
            # not by one user for themselves.
            is_tenant_wide = grant.get("consentType") == "AllPrincipals"
            tenant_wide += is_tenant_wide

            risky = sorted(set(scopes) & self.HIGH_IMPACT)
            if risky:
                high_impact_grants.append(
                    {
                        "client_id": grant.get("clientId"),
                        "consent_type": grant.get("consentType"),
                        "is_tenant_wide": is_tenant_wide,
                        "high_impact_scopes": ", ".join(risky),
                    }
                )

        return {
            "grant_count": len(grants),
            "tenant_wide_grants": tenant_wide,
            "user_consented_grants": len(grants) - tenant_wide,
            "high_impact_grant_count": len(high_impact_grants),
            "tenant_wide_high_impact_count": sum(
                1 for g in high_impact_grants if g["is_tenant_wide"]
            ),
            "distinct_scopes": len(scope_counter),
            "top_scopes": [{"scope": s, "count": n} for s, n in scope_counter.most_common(25)],
            "high_impact_grants": high_impact_grants[:200],
        }


# --------------------------------------------------------------------------
# Privileged access
# --------------------------------------------------------------------------


@register_collector
class PrivilegedAccessCollector(GraphCollector):
    """Standing versus eligible privilege (PIM). Entra ID P2."""

    key = "entra.pim"
    display_name = "Privileged Identity Management"
    endpoint = "/roleManagement/directory/roleEligibilityScheduleInstances"
    required_scopes = ["RoleManagement.Read.Directory"]
    answers = ["IAM-005", "IAM-017"]
    is_optional = True  # Requires Entra ID P2.

    def collect(self, client, tenant):
        try:
            eligible = list(
                client.list("/roleManagement/directory/roleEligibilityScheduleInstances")
            )
        except UnauthorisedError:
            raise
        except Exception as exc:
            # A tenant without P2 answers with an error rather than an empty
            # list; that is a licensing fact, not a failure.
            return {
                "pim_available": False,
                "eligible_assignments": 0,
                "note": f"Privileged Identity Management is not available: {exc}",
            }

        active = list(client.list("/roleManagement/directory/roleAssignmentScheduleInstances"))
        permanent = [a for a in active if a.get("assignmentType") == "Assigned"]
        # Standing privilege: assigned directly rather than activated, with no
        # end date. Emergency access accounts legitimately appear here, which
        # is why the scoring rule allows for them rather than this filter.
        standing = [
            a
            for a in permanent
            if a.get("roleDefinitionId") in PRIVILEGED_ROLE_TEMPLATES and not a.get("endDateTime")
        ]
        standing_by_role = Counter(
            PRIVILEGED_ROLE_TEMPLATES[a["roleDefinitionId"]] for a in standing
        )

        return {
            "pim_available": True,
            "eligible_assignments": len(eligible),
            "active_assignments": len(active),
            "permanent_assignments": len(permanent),
            "standing_privileged_assignments": len(standing),
            "standing_global_admin_assignments": standing_by_role.get("Global Administrator", 0),
            "standing_by_role": [
                {"role": role, "count": n} for role, n in standing_by_role.most_common()
            ],
            # Eligible-but-not-active is the point of PIM: privilege that must
            # be deliberately activated leaves a far smaller standing surface.
            "uses_eligible_model": len(eligible) > 0,
        }


@register_collector
class RiskyUsersCollector(GraphCollector):
    """Identity Protection risk state. Entra ID P2."""

    key = "entra.risky_users"
    display_name = "Identity Protection risk"
    endpoint = "/identityProtection/riskyUsers"
    required_scopes = ["IdentityRiskyUser.Read.All"]
    answers = ["IAM-018"]
    is_optional = True

    def collect(self, client, tenant):
        users = list(client.list("/identityProtection/riskyUsers", max_pages=10))
        levels = Counter(u.get("riskLevel") for u in users)
        states = Counter(u.get("riskState") for u in users)
        at_risk = [u for u in users if u.get("riskState") in ("atRisk", "confirmedCompromised")]
        return {
            "risky_user_count": len(users),
            "at_risk_count": len(at_risk),
            # The level counts include users already remediated or dismissed;
            # this is the population still waiting for someone to act.
            "high_risk_untriaged": sum(1 for u in at_risk if u.get("riskLevel") == "high"),
            "high_risk_count": levels.get("high", 0),
            "medium_risk_count": levels.get("medium", 0),
            "confirmed_compromised": states.get("confirmedCompromised", 0),
            "dismissed": states.get("dismissed", 0),
            "by_level": dict(levels),
            "by_state": dict(states),
        }


@register_collector
class AccessReviewsCollector(GraphCollector):
    """Whether access is ever re-examined. Entra ID P2."""

    key = "entra.access_reviews"
    display_name = "Access reviews"
    endpoint = "/identityGovernance/accessReviews/definitions"
    required_scopes = ["AccessReview.Read.All"]
    answers = ["IAM-005"]
    is_optional = True

    def collect(self, client, tenant):
        definitions = list(client.list("/identityGovernance/accessReviews/definitions"))
        active = [d for d in definitions if d.get("status") == "InProgress"]

        # What a review covers is only recorded in its scope query, so the
        # target is recognised from that text. Inactive definitions still count:
        # a recurring review sits between instances most of the time.
        def covers(definition, *markers):
            text = json.dumps(
                [definition.get("scope"), definition.get("instanceEnumerationScope")]
            ).lower()
            return all(marker in text for marker in markers)

        return {
            "definition_count": len(definitions),
            "active_count": len(active),
            "reviews_privileged_roles": any(covers(d, "rolemanagement") for d in definitions),
            "reviews_guests": any(covers(d, "usertype eq 'guest'") for d in definitions),
            # Access granted and never reviewed accumulates indefinitely; this
            # is the control that stops it.
            "has_reviews": len(definitions) > 0,
            "definitions": [
                {
                    "name": d.get("displayName"),
                    "status": d.get("status"),
                    "scope": str((d.get("scope") or {}).get("@odata.type", "")).rsplit(".", 1)[-1],
                }
                for d in definitions[:100]
            ],
        }


# --------------------------------------------------------------------------
# Devices
# --------------------------------------------------------------------------


@register_collector
class DeviceInventoryCollector(GraphCollector):
    key = "entra.devices"
    display_name = "Registered device inventory"
    endpoint = "/devices"
    required_scopes = ["Directory.Read.All"]
    answers = ["IAM-019", "OPS-012"]

    def collect(self, client, tenant):
        now = datetime.now(UTC)
        stale_cutoff = now - timedelta(days=90)

        total = compliant = managed = stale = disabled = 0
        os_counter = Counter()
        trust_counter = Counter()

        for device in client.list(
            "/devices",
            params={
                "$select": (
                    "id,displayName,operatingSystem,isCompliant,isManaged,"
                    "accountEnabled,approximateLastSignInDateTime,trustType"
                )
            },
            max_pages=40,
        ):
            total += 1
            os_counter[device.get("operatingSystem") or "unknown"] += 1
            trust_counter[device.get("trustType") or "unknown"] += 1
            compliant += bool(device.get("isCompliant"))
            managed += bool(device.get("isManaged"))
            disabled += not device.get("accountEnabled", True)

            last = _parse(device.get("approximateLastSignInDateTime"))
            if last is not None and last < stale_cutoff:
                stale += 1

        def pct(part):
            return round(part / total * 100, 1) if total else 0.0

        return {
            "device_count": total,
            "compliant_count": compliant,
            "compliance_pct": pct(compliant),
            "managed_count": managed,
            "managed_pct": pct(managed),
            # Stale device records are a housekeeping problem that becomes a
            # security one: they remain valid identities.
            "stale_90_days": stale,
            "disabled_count": disabled,
            "by_operating_system": [
                {"os": os_name, "count": n} for os_name, n in os_counter.most_common()
            ],
            "by_trust_type": dict(trust_counter),
        }
