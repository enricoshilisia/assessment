"""Zero Trust framework: content, collectors and the scoring states it relies on.

The framework's expressions read collector payloads by key, and a mistyped key
does not fail loudly — the rule cannot be evaluated and the control drops to
"not assessed". So the central test here runs the real collectors against a
simulated Graph tenant and scores every control against what they emit.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.core.management import call_command

from apps.catalog.models import Control
from apps.catalog.services import FrameworkImportError, export_framework, import_framework
from apps.collectors.microsoft.entra_identity import summarise_conditional_access
from apps.collectors.models import CollectionRun
from apps.collectors.registry import autodiscover, get_collector, registered_keys
from apps.core.models import FindingStatus, Severity
from apps.engagements.models import Assessment
from apps.scoring import engine
from apps.scoring.engine import licence_gap, score_assessment, score_control
from apps.scoring.evaluator import render_template

from . import zt_scenarios

YAML_PATH = Path(settings.BASE_DIR) / "frameworks" / "zero-trust.yaml"

GLOBAL_ADMIN = "62e90394-69f5-4237-9190-012177145e10"
SECURITY_ADMIN = "194ae4cb-b126-40b2-bd5b-6091b380977d"
PHISHING_RESISTANT = "00000000-0000-0000-0000-000000000004"


@pytest.fixture(scope="module", autouse=True)
def discovered():
    autodiscover()


@pytest.fixture
def zero_trust(db):
    call_command("seed_taxonomy", verbosity=0)
    return import_framework(YAML_PATH.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# A simulated Graph tenant
# --------------------------------------------------------------------------


class FakeGraph:
    """Answers the paths the identity collectors call, from a dict of routes."""

    def __init__(self, routes: dict):
        self.routes = routes

    def get(self, path, *, params=None, beta=False):
        if path not in self.routes:
            raise KeyError(path)
        return self.routes[path]

    def list(self, path, *, params=None, beta=False, max_pages=200):
        yield from self.get(path, params=params, beta=beta).get("value", [])


def _iso(days_ago: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")


def _values(*items):
    return {"value": list(items)}


def weak_tenant() -> dict:
    """A tenant that fails nearly everything — the honest picture of many SMEs."""
    admins = [{"id": f"a{i}", "userPrincipalName": f"admin{i}@contoso.com"} for i in range(7)]
    members = [
        *({**a, "@odata.type": "#microsoft.graph.user"} for a in admins),
        {
            "id": "g1",
            "userPrincipalName": "partner_fabrikam.com#EXT#@contoso.onmicrosoft.com",
            "@odata.type": "#microsoft.graph.user",
        },
        {"id": "sp1", "@odata.type": "#microsoft.graph.servicePrincipal"},
    ]
    routes = {
        "/reports/authenticationMethods/userRegistrationDetails": _values(
            *(
                # Users 0 and 9 are admins; 9 has no MFA registered.
                {
                    "isMfaCapable": i < 6,
                    "isAdmin": i in (0, 9),
                    "methodsRegistered": ["mobilePhone"],
                }
                for i in range(10)
            )
        ),
        "/identity/conditionalAccess/policies": _values(
            {
                "displayName": "MFA for everyone (report-only)",
                "state": "enabledForReportingButNotEnforced",
                "conditions": {
                    "users": {"includeUsers": ["All"]},
                    "applications": {"includeApplications": ["All"]},
                },
                "grantControls": {"builtInControls": ["mfa"]},
            }
        ),
        "/policies/authenticationStrengthPolicies": _values(),
        "/directoryRoles": _values({"id": "r1", "displayName": "Global Administrator"}),
        "/directoryRoles/r1/members": _values(*members),
        "/users/a0": {"userType": "Member", "onPremisesSyncEnabled": True},
        "/users/g1": {"userType": "Guest", "onPremisesSyncEnabled": None},
        "/roleManagement/directory/roleEligibilityScheduleInstances": _values(),
        "/roleManagement/directory/roleAssignmentScheduleInstances": _values(
            *({"assignmentType": "Assigned", "roleDefinitionId": GLOBAL_ADMIN} for _ in range(5))
        ),
        "/identityGovernance/accessReviews/definitions": _values(),
        "/policies/authenticationMethodsPolicy": {
            "policyMigrationState": "preMigration",
            "authenticationMethodConfigurations": [
                {"id": "sms", "state": "enabled"},
                {"id": "voice", "state": "enabled"},
                {"id": "fido2", "state": "disabled"},
                {"id": "temporaryAccessPass", "state": "enabled", "isUsableOnce": False},
                {
                    "id": "microsoftAuthenticator",
                    "state": "enabled",
                    "featureSettings": {
                        "displayAppInformationRequiredState": {"state": "disabled"},
                        "displayLocationInformationRequiredState": {"state": "disabled"},
                    },
                },
            ],
        },
        "/domains": _values({"id": "contoso.com", "passwordValidityPeriodInDays": 90}),
        "/identity/conditionalAccess/namedLocations": _values(),
        "/policies/authorizationPolicy": {
            "defaultUserRolePermissions": {
                "allowedToCreateApps": True,
                "allowedToCreateTenants": True,
                "permissionGrantPoliciesAssigned": [
                    "ManagePermissionGrantsForSelf.microsoft-user-default-legacy"
                ],
            },
            "guestUserRoleId": "a0b1b346-4d3a-4e8b-98f8-753987be4970",
            "allowInvitesFrom": "everyone",
            "blockMsolPowerShell": False,
            "allowEmailVerifiedUsersToJoinOrganization": True,
        },
        "/policies/adminConsentRequestPolicy": {"isEnabled": False, "reviewers": []},
        "/applications": _values(
            {
                "displayName": "Payroll sync",
                "passwordCredentials": [{"endDateTime": _iso(-1500)}],
                "keyCredentials": [],
            }
        ),
        "/oauth2PermissionGrants": _values(
            {"clientId": "c1", "consentType": "AllPrincipals", "scope": "Mail.Read User.Read"}
        ),
        "/users": _values(
            {"mail": "a@fabrikam.com", "signInActivity": {"lastSignInDateTime": _iso(200)}},
            {"mail": "b@fabrikam.com", "createdDateTime": _iso(400)},
            {"mail": "c@fabrikam.com", "signInActivity": {"lastSignInDateTime": _iso(3)}},
            {"mail": "d@fabrikam.com", "signInActivity": {"lastSignInDateTime": _iso(10)}},
        ),
        "/policies/crossTenantAccessPolicy/default": {
            "b2bCollaborationInbound": {"usersAndGroups": {"accessType": "allowed"}},
            "b2bCollaborationOutbound": {"usersAndGroups": {"accessType": "allowed"}},
        },
        "/policies/crossTenantAccessPolicy/partners": _values(),
        "/identityProtection/riskyUsers": _values(
            {"riskLevel": "high", "riskState": "atRisk"},
            {"riskLevel": "high", "riskState": "atRisk"},
            {"riskLevel": "medium", "riskState": "remediated"},
        ),
    }
    for admin in admins[1:]:
        routes[f"/users/{admin['id']}"] = {"userType": "Member", "onPremisesSyncEnabled": None}
    return routes


def hardened_tenant() -> dict:
    """A tenant configured the way the framework asks — every control should pass."""
    privileged = {"includeRoles": [GLOBAL_ADMIN, SECURITY_ADMIN], "excludeUsers": ["bg1"]}
    custom_strength = "11111111-1111-1111-1111-111111111111"
    policies = [
        {
            "displayName": "MFA all users",
            "conditions": {
                "users": {"includeUsers": ["All"]},
                "applications": {"includeApplications": ["All"]},
            },
            "grantControls": {"builtInControls": ["mfa"]},
        },
        {
            "displayName": "Block legacy auth",
            "conditions": {
                "users": {"includeUsers": ["All"]},
                "applications": {"includeApplications": ["All"]},
                "clientAppTypes": ["exchangeActiveSync", "other"],
            },
            "grantControls": {"builtInControls": ["block"]},
        },
        {
            "displayName": "Block device code and transfer",
            "conditions": {
                "users": {"includeUsers": ["All"]},
                "authenticationFlows": {"transferMethods": "deviceCodeFlow,authenticationTransfer"},
            },
            "grantControls": {"builtInControls": ["block"]},
        },
        {
            "displayName": "Protect registration",
            "conditions": {
                "users": {"includeUsers": ["All"]},
                "applications": {
                    "includeUserActions": [
                        "urn:user:registersecurityinfo",
                        "urn:user:registerdevice",
                    ]
                },
            },
            "grantControls": {"builtInControls": ["mfa"]},
        },
        {
            "displayName": "Risk",
            "conditions": {
                "users": {"includeUsers": ["All"]},
                "userRiskLevels": ["high"],
                "signInRiskLevels": ["high", "medium"],
            },
            "grantControls": {"builtInControls": ["mfa", "passwordChange"], "operator": "AND"},
        },
        {
            "displayName": "Managed devices",
            "conditions": {"users": {"includeUsers": ["All"]}},
            "grantControls": {"builtInControls": ["compliantDevice", "domainJoinedDevice"]},
        },
        {
            "displayName": "Admins phishing-resistant (built-in)",
            "conditions": {"users": {"includeRoles": [GLOBAL_ADMIN]}},
            "grantControls": {"authenticationStrength": {"id": PHISHING_RESISTANT}},
            "sessionControls": {"signInFrequency": {"isEnabled": True, "value": 4}},
        },
        {
            "displayName": "Admins phishing-resistant (custom strength)",
            "conditions": {"users": privileged},
            "grantControls": {"authenticationStrength": {"id": custom_strength}},
        },
    ]
    # Every privileged role, so the "all roles covered" rule passes too.
    from apps.collectors.microsoft.entra_identity import PRIVILEGED_ROLE_TEMPLATES

    policies[-1]["conditions"]["users"]["includeRoles"] = list(PRIVILEGED_ROLE_TEMPLATES)
    for policy in policies:
        policy["state"] = "enabled"

    return {
        "/reports/authenticationMethods/userRegistrationDetails": _values(
            *(
                {"isMfaCapable": True, "isAdmin": i < 3, "methodsRegistered": ["fido2SecurityKey"]}
                for i in range(40)
            )
        ),
        "/identity/conditionalAccess/policies": _values(*policies),
        "/policies/authenticationStrengthPolicies": _values(
            {"id": custom_strength, "allowedCombinations": ["fido2", "windowsHelloForBusiness"]}
        ),
        "/directoryRoles": _values({"id": "r1", "displayName": "Global Administrator"}),
        "/directoryRoles/r1/members": _values(
            *(
                {
                    "id": f"a{i}",
                    "userPrincipalName": f"admin{i}@contoso.com",
                    "@odata.type": "#microsoft.graph.user",
                }
                for i in range(3)
            )
        ),
        **{f"/users/a{i}": {"userType": "Member", "onPremisesSyncEnabled": None} for i in range(3)},
        "/roleManagement/directory/roleEligibilityScheduleInstances": _values(
            *({"roleDefinitionId": GLOBAL_ADMIN} for _ in range(4))
        ),
        "/roleManagement/directory/roleAssignmentScheduleInstances": _values(
            {"assignmentType": "Assigned", "roleDefinitionId": GLOBAL_ADMIN},
            {"assignmentType": "Assigned", "roleDefinitionId": GLOBAL_ADMIN},
            {
                "assignmentType": "Activated",
                "roleDefinitionId": GLOBAL_ADMIN,
                "endDateTime": _iso(-1),
            },
        ),
        "/identityGovernance/accessReviews/definitions": _values(
            {
                "displayName": "Quarterly admin review",
                "status": "NotStarted",
                "scope": {
                    "@odata.type": "#microsoft.graph.principalResourceMembershipsScope",
                    "resourceScopes": [
                        {"query": "/roleManagement/directory/roleDefinitions/62e90394"}
                    ],
                },
            },
            {
                "displayName": "Guest review",
                "status": "InProgress",
                "scope": {"query": "/users?$filter=(userType eq 'Guest')"},
            },
        ),
        "/policies/authenticationMethodsPolicy": {
            "policyMigrationState": "migrationComplete",
            "authenticationMethodConfigurations": [
                {"id": "sms", "state": "disabled"},
                {"id": "voice", "state": "disabled"},
                {"id": "fido2", "state": "enabled", "isAttestationEnforced": True},
                {"id": "temporaryAccessPass", "state": "enabled", "isUsableOnce": True},
                {
                    "id": "microsoftAuthenticator",
                    "state": "enabled",
                    "featureSettings": {
                        "displayAppInformationRequiredState": {"state": "enabled"},
                        "displayLocationInformationRequiredState": {"state": "enabled"},
                    },
                },
            ],
        },
        "/domains": _values({"id": "contoso.com", "passwordValidityPeriodInDays": 2147483647}),
        "/settings": _values(
            {
                "displayName": "Password Rule Settings",
                "values": [
                    {"name": "BannedPasswordList", "value": "contoso\tkenchic"},
                    {"name": "LockoutThreshold", "value": "5"},
                    {"name": "LockoutDurationInSeconds", "value": "120"},
                ],
            }
        ),
        "/identity/conditionalAccess/namedLocations": _values(
            {
                "@odata.type": "#microsoft.graph.ipNamedLocation",
                "displayName": "HQ",
                "ipRanges": [{}],
            }
        ),
        "/policies/authorizationPolicy": {
            "defaultUserRolePermissions": {
                "allowedToCreateApps": False,
                "allowedToCreateTenants": False,
                "permissionGrantPoliciesAssigned": [
                    "ManagePermissionGrantsForSelf.microsoft-user-default-low"
                ],
            },
            "guestUserRoleId": "2af84b1e-32c8-42b7-82bc-daa82404023b",
            "allowInvitesFrom": "adminsAndGuestInviters",
            "blockMsolPowerShell": True,
            "allowEmailVerifiedUsersToJoinOrganization": False,
        },
        "/policies/adminConsentRequestPolicy": {"isEnabled": True, "reviewers": [{"query": "x"}]},
        "/applications": _values(
            {
                "displayName": "Payroll sync",
                "passwordCredentials": [],
                "keyCredentials": [{"endDateTime": _iso(-300)}],
            }
        ),
        "/oauth2PermissionGrants": _values(
            {"clientId": "c1", "consentType": "Principal", "scope": "User.Read"}
        ),
        "/users": _values(
            {"mail": "a@fabrikam.com", "signInActivity": {"lastSignInDateTime": _iso(5)}},
        ),
        "/policies/crossTenantAccessPolicy/default": {
            "b2bCollaborationInbound": {"usersAndGroups": {"accessType": "blocked"}},
            "b2bCollaborationOutbound": {"usersAndGroups": {"accessType": "blocked"}},
        },
        "/policies/crossTenantAccessPolicy/partners": _values({"tenantId": "t1"}),
        "/identityProtection/riskyUsers": _values(
            {"riskLevel": "high", "riskState": "remediated"},
        ),
    }


def scenario(identity_routes: dict, rest: dict) -> dict:
    """Join the identity Graph routes with the other pillars' sources."""
    return {**rest, "graph": {**identity_routes, **rest["graph"]}}


def weak_scenario() -> dict:
    return scenario(weak_tenant(), zt_scenarios.weak())


def hardened_scenario() -> dict:
    return scenario(hardened_tenant(), zt_scenarios.hardened())


def collect_all(framework, data, monkeypatch) -> dict[str, dict]:
    """Run every collector the framework names against one simulated tenant."""
    from apps.collectors.azure import network_security, security_operations
    from apps.collectors.azure.base import AzureCollector
    from apps.collectors.powershell import exo_security
    from apps.collectors.powershell.runner import PowerShellCollector

    arm = data["arm"]
    for module in (network_security, security_operations):
        monkeypatch.setattr(
            module,
            "arm_list",
            lambda client, path, api, **kw: list(arm.get(path) or []),
            raising=False,
        )
        monkeypatch.setattr(
            module, "arm_get", lambda client, path, api: arm.get(path), raising=False
        )
    monkeypatch.setattr(
        AzureCollector,
        "subscriptions_in_scope",
        staticmethod(lambda tenant: [SimpleNamespace(subscription_id="sub1", display_name="Prod")]),
    )
    monkeypatch.setattr(exo_security, "txt_records", lambda name: data["dns"].get(name, []))

    graph = FakeGraph(data["graph"])
    payloads = {}
    keys = set(
        Control.objects.filter(pillar__framework=framework).values_list("collector_key", flat=True)
    )
    for key in keys:
        collector = get_collector(key)
        if isinstance(collector, PowerShellCollector):
            payloads[key] = collector.shape(data["sidecar"][collector.script])
        elif isinstance(collector, AzureCollector):
            payloads[key] = collector.collect(None, None)
        else:
            payloads[key] = collector.collect(graph, None)
    return payloads


def statuses(framework, payloads) -> dict[str, str]:
    result = {}
    for control in Control.objects.filter(pillar__framework=framework).prefetch_related(
        "scoring_rules"
    ):
        outcome = score_control(control, payloads)
        result[control.code] = outcome["status"] if outcome else None
    return result


# --------------------------------------------------------------------------
# Content integrity
# --------------------------------------------------------------------------


def test_framework_imports_with_every_control_mapped_and_bound(zero_trust):
    controls = Control.objects.filter(pillar__framework=zero_trust)
    assert controls.count() >= 110
    assert zero_trust.unmapped_control_count == 0
    assert "Import warning" not in zero_trust.description

    unknown = set(controls.values_list("collector_key", flat=True)) - set(registered_keys())
    assert not unknown, f"Controls name collectors that do not exist: {unknown}"


def test_every_control_evaluates_against_real_collector_output(zero_trust, monkeypatch):
    """A mistyped payload key would surface here as None, not in a customer report."""
    for data in (weak_scenario(), hardened_scenario()):
        unevaluable = [
            code
            for code, s in statuses(zero_trust, collect_all(zero_trust, data, monkeypatch)).items()
            if s is None
        ]
        assert not unevaluable, f"Controls could not be evaluated: {unevaluable}"


def test_a_hardened_tenant_passes_every_control(zero_trust, monkeypatch):
    result = statuses(zero_trust, collect_all(zero_trust, hardened_scenario(), monkeypatch))
    not_passed = {code: s for code, s in result.items() if s != FindingStatus.PASSED}
    assert not not_passed, f"Hardened tenant should pass everything: {not_passed}"


#: In the weak tenant, controls whose defaults or partial configuration already
#: meet the bar. Everything not listed here or below must fail.
WEAK_PASSES = {
    "ZT-CR-03",  # FIDO2 disabled, so attestation is moot
    "ZT-CR-08",  # Entra's default lockout threshold meets the control
    "ZT-CR-09",  # ... as does its default duration
    "ZT-DV-01",  # devices are enrolled, just unprotected
    "ZT-DV-30",  # iOS app protection is assigned (but weak — see ZT-DV-32)
    "ZT-DA-01",  # labels exist (but are never published — see ZT-DA-02)
    "ZT-SO-05",  # Sentinel exists (but lacks connectors — see ZT-SO-06)
}
#: Facts the API shows but cannot judge, which go to a consultant.
WEAK_INVESTIGATES = {
    "ZT-AC-06",  # device registration MFA may be set in device settings
    "ZT-AP-06",  # tenant-wide grants may be legitimate
    "ZT-DV-14",  # EDR onboarding may be done outside Intune
    "ZT-DV-17",  # Hello may be enabled tenant-wide at enrolment
    "ZT-DA-07",  # auto-labelling cmdlet unavailable
    "ZT-DA-22",  # insider risk cmdlet unavailable
    "ZT-NW-08",  # egress may route through Virtual WAN
}


def test_a_weak_tenant_fails_where_it_should(zero_trust, monkeypatch):
    result = statuses(zero_trust, collect_all(zero_trust, weak_scenario(), monkeypatch))

    wrong = {}
    for code, status in result.items():
        if code in WEAK_PASSES:
            expected = FindingStatus.PASSED
        elif code in WEAK_INVESTIGATES:
            expected = FindingStatus.INVESTIGATE
        else:
            expected = FindingStatus.FAILED
        if status != expected:
            wrong[code] = f"{status} (expected {expected})"
    assert not wrong, f"Weak tenant scored unexpectedly: {wrong}"


def test_import_refuses_an_unknown_impact_level(db):
    text = YAML_PATH.read_text(encoding="utf-8").replace("user_impact: low", "user_impact: tiny", 1)
    with pytest.raises(FrameworkImportError, match="user_impact"):
        import_framework(text)


def test_import_refuses_licence_plans_without_a_label(db):
    text = YAML_PATH.read_text(encoding="utf-8").replace(
        "        minimum_licence: Microsoft Entra ID P1\n", "", 1
    )
    with pytest.raises(FrameworkImportError, match="minimum_licence"):
        import_framework(text)


def test_export_round_trips_the_zero_trust_fields(zero_trust):
    exported = export_framework(zero_trust)
    zero_trust.delete()
    again = import_framework(exported)

    control = Control.objects.get(pillar__framework=again, code="ZT-PA-05")
    assert control.licence_service_plans == "AAD_PREMIUM_P2"
    assert control.minimum_licence == "Microsoft Entra ID P2"
    assert control.external_reference == "Microsoft ZTA 21815, 21816"
    assert control.implementation_cost == "high"
    assert control.scoring_rules.filter(outcome="investigate").exists()


# --------------------------------------------------------------------------
# Conditional Access analysis
# --------------------------------------------------------------------------


def test_report_only_policies_never_count_as_protection():
    summary = summarise_conditional_access(
        [
            {
                "state": "enabledForReportingButNotEnforced",
                "conditions": {
                    "users": {"includeUsers": ["All"]},
                    "applications": {"includeApplications": ["All"]},
                    "authenticationFlows": {"transferMethods": "deviceCodeFlow"},
                },
                "grantControls": {"builtInControls": ["block"]},
            }
        ],
        [],
    )
    assert summary["report_only_count"] == 1
    assert summary["enabled_count"] == 0
    assert not summary["blocks_device_code_flow"]


def test_a_custom_strength_is_phishing_resistant_only_if_every_combination_is():
    def policy(strength_id):
        return {
            "state": "enabled",
            "conditions": {"users": {"includeRoles": [GLOBAL_ADMIN]}},
            "grantControls": {"authenticationStrength": {"id": strength_id}},
        }

    strengths = [
        {"id": "strong", "allowedCombinations": ["fido2", "x509CertificateMultiFactor"]},
        {"id": "mixed", "allowedCombinations": ["fido2", "password,sms"]},
    ]
    assert summarise_conditional_access([policy("strong")], strengths)[
        "global_admin_phishing_resistant"
    ]
    assert not summarise_conditional_access([policy("mixed")], strengths)[
        "global_admin_phishing_resistant"
    ]


def test_an_authentication_strength_counts_as_requiring_mfa():
    summary = summarise_conditional_access(
        [
            {
                "state": "enabled",
                "conditions": {
                    "users": {"includeUsers": ["All"]},
                    "applications": {"includeApplications": ["All"]},
                },
                "grantControls": {"authenticationStrength": {"id": PHISHING_RESISTANT}},
            }
        ],
        [],
    )
    assert summary["requires_mfa_all_users"]


# --------------------------------------------------------------------------
# Scoring states
# --------------------------------------------------------------------------


def test_an_unevaluable_failure_condition_is_not_a_pass(zero_trust):
    """A missing payload key once fell through to "No issue identified"."""
    control = Control.objects.get(pillar__framework=zero_trust, code="ZT-AC-02")
    assert score_control(control, {"entra.conditional_access": {"policy_count": 3}}) is None


def test_licence_gap_requires_a_positive_reading_of_the_licences(zero_trust):
    control = Control.objects.get(pillar__framework=zero_trust, code="ZT-AC-07")
    p1_only = {"skus": [{"enabled": 25, "service_plans": ["AAD_PREMIUM", "EXCHANGE_S_STANDARD"]}]}
    p2 = {"skus": [{"enabled": 25, "service_plans": ["AAD_PREMIUM", "AAD_PREMIUM_P2"]}]}
    expired_p2 = {"skus": [{"enabled": 0, "service_plans": ["AAD_PREMIUM_P2"]}]}

    assert "Microsoft Entra ID P2" in licence_gap(control, {"graph.subscribed_skus": p1_only})
    assert licence_gap(control, {"graph.subscribed_skus": expired_p2})
    assert licence_gap(control, {"graph.subscribed_skus": p2}) is None
    # Licences unknown: score it, never assume absence.
    assert licence_gap(control, {}) is None


@pytest.fixture
def zt_assessment(zero_trust, engagement, tenant, consultant):
    run = CollectionRun.objects.create(tenant=tenant, triggered_by=consultant)
    return Assessment.objects.create(
        engagement=engagement, framework=zero_trust, tenant=tenant, collection_run=run
    )


def test_unlicensed_and_investigate_findings_are_reported_but_not_scored(
    zt_assessment, zero_trust, monkeypatch
):
    payloads = collect_all(zero_trust, weak_scenario(), monkeypatch)
    payloads["graph.subscribed_skus"] = {
        "skus": [{"enabled": 25, "service_plans": ["AAD_PREMIUM"]}]
    }
    monkeypatch.setattr(engine, "current_payloads", lambda tenant: dict(payloads))

    score_assessment(zt_assessment)
    findings = {f.control.code: f for f in zt_assessment.findings.select_related("control")}

    unlicensed = findings["ZT-AC-07"]
    assert unlicensed.status == FindingStatus.NOT_LICENSED
    assert unlicensed.final_score is None
    assert "Microsoft Entra ID P2" in unlicensed.observation

    investigate = findings["ZT-AP-06"]
    assert investigate.status == FindingStatus.INVESTIGATE
    assert investigate.final_score is None
    assert investigate.machine_score == Decimal("50")

    # P1-gated controls are licensed here and scored as normal.
    scored = findings["ZT-AC-02"]
    assert scored.status == FindingStatus.FAILED
    assert scored.final_score == 0
    assert scored.final_severity == Severity.HIGH
    assert scored.user_impact == "high"
    assert scored.effort == "quick"

    assert not any(f.status == FindingStatus.NOT_ASSESSED for f in findings.values()), (
        "every control had its collector, so nothing should be unassessed"
    )


def test_render_template_writes_name_lists_as_prose():
    text = render_template("Not covered: {roles}.", {"roles": ["Global Administrator", "Helpdesk"]})
    assert text == "Not covered: Global Administrator, Helpdesk."
