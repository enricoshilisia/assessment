"""Edge cases in the Zero Trust collectors that the scenario tests do not isolate.

Each of these is a way a collector could report a tenant as better protected
than it is — the failure mode that matters most in a security assessment.
"""

from types import SimpleNamespace

import pytest

from apps.collectors.azure import rest
from apps.collectors.azure.network_security import _exposes_management_port
from apps.collectors.base import UnauthorisedError
from apps.collectors.microsoft.intune import (
    IntuneComplianceCollector,
    IntuneEndpointSecurityCollector,
)
from apps.collectors.powershell.exo_security import ThreatProtectionCollector, dmarc_policy
from apps.collectors.powershell.purview import (
    InsiderRiskCollector,
    LabelPoliciesCollector,
    _policy_settings,
)

from .test_zero_trust import FakeGraph, _values
from .zt_scenarios import OVERVIEW


@pytest.mark.parametrize(
    ("ranges", "exposed"),
    [
        (["3389"], True),
        (["*"], True),
        (["3000-4000"], True),
        (["20-23"], True),
        (["443", "80"], False),
        (["8000-9000"], False),
        ([], False),
    ],
)
def test_management_port_detection_reads_ranges(ranges, exposed):
    assert _exposes_management_port(ranges) is exposed


@pytest.mark.parametrize(
    ("records", "policy"),
    [
        (["v=DMARC1; p=reject; rua=mailto:x@y"], "reject"),
        (["v=DMARC1;p=quarantine"], "quarantine"),
        (["V=DMARC1; P=None"], "none"),
        (["v=DMARC1; rua=mailto:x@y"], "none"),  # no p= tag defaults to monitoring
        (["v=spf1 -all"], None),
        ([], None),
    ],
)
def test_dmarc_policy_parsing(records, policy):
    assert dmarc_policy(records) == policy


def test_label_policy_settings_parse_powershell_pairs():
    settings = _policy_settings(
        {
            "Settings": [
                "[mandatory, true]",
                "[defaultlabelid, 9f1c]",
                "[Disablemandatoryinoutlook, False]",
            ]
        }
    )
    assert settings == {
        "mandatory": "true",
        "defaultlabelid": "9f1c",
        "disablemandatoryinoutlook": "false",
    }


def test_disabled_label_policies_do_not_make_labelling_mandatory():
    payload = LabelPoliciesCollector().shape(
        {
            "labels": [{"Name": "General"}],
            "label_policies": [{"Enabled": False, "Settings": ["[mandatory, true]"]}],
        }
    )
    assert not payload["mandatory_labelling"]


def test_an_unavailable_purview_area_is_not_reported_as_empty():
    """No cmdlet means no licence — not "zero insider risk policies"."""
    payload = InsiderRiskCollector().shape(
        {"insider_risk_policies": [], "unavailable": [{"area": "insider_risk_policies"}]}
    )
    assert payload["available"] is False


def test_an_unassigned_compliance_policy_covers_nothing():
    routes = {
        "/deviceManagement/deviceCompliancePolicies": _values(
            {"@odata.type": "#microsoft.graph.windows10CompliancePolicy", "assignments": []}
        ),
        "/deviceManagement": {"settings": {"secureByDefault": True}},
        "/deviceManagement/managedDeviceOverview": OVERVIEW,
    }
    payload = IntuneComplianceCollector().collect(FakeGraph(routes), None)
    assert payload["unassigned_policy_count"] == 1
    assert "windows" in payload["platforms_without_policy"]


def test_an_unassigned_endpoint_security_policy_protects_nothing():
    routes = {
        "/deviceManagement/configurationPolicies": _values(
            {
                "platforms": "windows10",
                "isAssigned": False,
                "templateReference": {"templateFamily": "endpointSecurityDiskEncryption"},
            }
        ),
        "/deviceManagement/deviceConfigurations": _values(),
        "/deviceManagement/managedDeviceOverview": OVERVIEW,
    }
    payload = IntuneEndpointSecurityCollector().collect(FakeGraph(routes), None)
    assert payload["windows_bitlocker"] is False


def test_safe_links_policy_without_an_enabled_rule_is_not_protection():
    payload = ThreatProtectionCollector().shape(
        {
            "safe_links_policies": [{"Name": "Corp", "EnableSafeLinksForEmail": True}],
            "safe_links_rules": [{"SafeLinksPolicy": "Corp", "State": "Disabled"}],
            "preset_policy_rules": [],
        }
    )
    assert payload["safe_links_enabled"] is False


def test_safe_links_cmdlets_missing_means_not_licensed_not_disabled():
    payload = ThreatProtectionCollector().shape(
        {"unavailable": [{"area": "safe_links_policies"}, {"area": "safe_attachment_policies"}]}
    )
    assert payload["mdo_available"] is False


# --------------------------------------------------------------------------
# ARM REST
# --------------------------------------------------------------------------


class _Response:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self._body = body or {}
        self.headers = headers or {}
        self.text = str(body)

    def json(self):
        return self._body


@pytest.fixture
def credential():
    return SimpleNamespace(get_token=lambda scope: SimpleNamespace(token="t"))


def test_an_unregistered_provider_is_an_empty_estate(credential, monkeypatch):
    monkeypatch.setattr(
        rest.requests,
        "get",
        lambda *a, **k: _Response(409, {"error": {"code": "MissingSubscriptionRegistration"}}),
    )
    assert (
        rest.arm_list(credential, "/subscriptions/s/providers/Microsoft.SecurityInsights/x", "v")
        == []
    )


def test_a_refusal_is_unauthorised_not_empty(credential, monkeypatch):
    monkeypatch.setattr(
        rest.requests,
        "get",
        lambda *a, **k: _Response(403, {"error": {"code": "AuthorizationFailed"}}),
    )
    with pytest.raises(UnauthorisedError):
        rest.arm_list(credential, "/subscriptions/s/providers/Microsoft.Network/x", "v")


def test_arm_list_follows_next_link(credential, monkeypatch):
    pages = iter(
        [
            _Response(200, {"value": [{"n": 1}], "nextLink": "https://management.azure.com/next"}),
            _Response(200, {"value": [{"n": 2}]}),
        ]
    )
    monkeypatch.setattr(rest.requests, "get", lambda *a, **k: next(pages))
    assert [i["n"] for i in rest.arm_list(credential, "/x", "v")] == [1, 2]


class _RefusingGraph(FakeGraph):
    """Raises the refusal Graph returns for one path; answers the rest normally."""

    def __init__(self, routes, refused_path, message):
        super().__init__(routes)
        self.refused_path, self.message = refused_path, message

    def get(self, path, *, params=None, beta=False):
        if path == self.refused_path:
            raise UnauthorisedError(self.message)
        return super().get(path, params=params, beta=beta)


def test_unsupported_app_only_setting_does_not_sink_the_intune_collector():
    from apps.collectors.microsoft.intune import IntuneTenantSettingsCollector

    graph = _RefusingGraph(
        {
            "/deviceManagement/mobileThreatDefenseConnectors": _values(
                {"id": "fc780465-2017-40d4-a0c5-307022471b92", "partnerState": "enabled"}
            ),
            "/deviceManagement/deviceEnrollmentConfigurations": _values(),
        },
        "/policies/mobileDeviceManagementPolicies",
        "Graph refused .../beta/policies/mobileDeviceManagementPolicies: 401 Unsupported app-only call.",
    )
    payload = IntuneTenantSettingsCollector().collect(graph, None)
    assert payload["mdm_user_scope"] == "unknown"
    assert payload["defender_connector_enabled"] is True


def test_defender_for_identity_not_onboarded_is_a_fact_not_an_access_gap():
    from apps.collectors.microsoft.defender import IdentityHealthCollector

    graph = _RefusingGraph(
        {},
        "/security/identities/healthIssues",
        "Graph refused .../healthIssues: 403 Tenant is not onboarded to Microsoft Defender for Identity.",
    )
    payload = IdentityHealthCollector().collect(graph, None)
    assert payload["onboarded"] is False
    assert payload["sensors_readable"] and payload["sensor_count"] == 0


def test_a_genuine_refusal_still_propagates():
    from apps.collectors.microsoft.defender import IdentityHealthCollector

    graph = _RefusingGraph({}, "/security/identities/healthIssues", "403 Forbidden")
    with pytest.raises(UnauthorisedError):
        IdentityHealthCollector().collect(graph, None)
