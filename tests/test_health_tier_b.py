"""Tier B health check: two independent prerequisites, reported separately.

The bug this pins: a certificate that could not be retrieved was reported with
"Global Reader not assigned" and the Global Reader command as its remediation —
sending a customer to redo a role assignment that was already correct.
"""

from unittest.mock import patch

import pytest

from apps.collectors.health import _probe_tier_b, service_principal_has_role


class _Client:
    """Minimal Graph stub. `get` returns whatever the test queued for the path."""

    def __init__(self, responses):
        self.responses = responses

    def get(self, path, params=None):
        for prefix, value in self.responses.items():
            if path.startswith(prefix):
                if isinstance(value, Exception):
                    raise value
                return value
        return {"value": []}


SP = {"value": [{"id": "sp-object-id"}]}


def _member_of(*roles):
    return {
        "value": [
            {"@odata.type": "#microsoft.graph.directoryRole", "displayName": r} for r in roles
        ]
    }


# --------------------------------------------------------------------------
# Role lookup
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_role_is_found_via_member_of(tenant):
    client = _Client(
        {
            "/servicePrincipals/sp-object-id/memberOf": _member_of("Global Reader"),
            "/servicePrincipals": SP,
        }
    )
    with patch("apps.collectors.graph_client.GraphRestClient", return_value=client):
        assigned, message = service_principal_has_role(tenant)
    assert assigned is True
    assert "Global Reader is assigned" in message


@pytest.mark.django_db
def test_role_absence_lists_what_is_held(tenant):
    client = _Client(
        {
            "/servicePrincipals/sp-object-id/memberOf": _member_of("Directory Readers"),
            "/servicePrincipals": SP,
        }
    )
    with patch("apps.collectors.graph_client.GraphRestClient", return_value=client):
        assigned, message = service_principal_has_role(tenant)
    assert assigned is False
    assert "Directory Readers" in message


@pytest.mark.django_db
def test_missing_service_principal_is_reported_as_no_consent(tenant):
    client = _Client({"/servicePrincipals": {"value": []}})
    with patch("apps.collectors.graph_client.GraphRestClient", return_value=client):
        assigned, message = service_principal_has_role(tenant)
    assert assigned is False
    assert "consent" in message.lower()


@pytest.mark.django_db
def test_probe_failure_is_undetermined_not_unassigned(tenant):
    """A failed probe must not be reported as "the role is missing"."""
    client = _Client({"/servicePrincipals": RuntimeError("network unreachable")})
    with patch("apps.collectors.graph_client.GraphRestClient", return_value=client):
        assigned, message = service_principal_has_role(tenant)
    assert assigned is None
    assert "Could not determine" in message


@pytest.mark.django_db
def test_undetermined_role_claims_neither_missing_nor_remediation(tenant):
    """The regression from the live health check.

    An unreadable probe rendered as "Missing: Global Reader" with the
    reassignment command — the same false negative that cost several rounds
    against a role that was already correctly assigned.
    """
    with (
        patch(
            "apps.collectors.health.service_principal_has_role",
            return_value=(None, "Could not determine role assignment: boom"),
        ),
        patch("apps.collectors.auth.tier_b_credential"),
    ):
        outcomes = _probe_tier_b(tenant, {"exchange_compliance": 14})

    role = outcomes["exchange_directory_role"]
    assert role["missing_roles"] == []
    assert role["remediation"] == ""
    assert "NOT been shown to be missing" in role["message"]


@pytest.mark.django_db
def test_tier_c_with_no_collectors_is_not_a_failure(tenant):
    from apps.collectors.health import _probe_tier_c

    outcome = _probe_tier_c(tenant, {})["power_platform"]
    assert outcome["is_reachable"] is True
    assert "Not applicable" in outcome["message"]


# --------------------------------------------------------------------------
# The two-row probe
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_certificate_and_role_are_reported_as_separate_rows(tenant):
    client = _Client(
        {
            "/servicePrincipals/sp-object-id/memberOf": _member_of("Global Reader"),
            "/servicePrincipals": SP,
        }
    )
    with (
        patch("apps.collectors.graph_client.GraphRestClient", return_value=client),
        patch(
            "apps.collectors.health.service_principal_has_role",
            return_value=(True, "Global Reader is assigned."),
        ),
    ):
        outcomes = _probe_tier_b(tenant, {"exchange_compliance": 14})

    assert set(outcomes) == {"exchange_certificate", "exchange_directory_role"}


@pytest.mark.django_db
def test_certificate_failure_does_not_blame_the_directory_role(tenant):
    """The regression. A cert problem must not recommend the role command."""
    from contextlib import contextmanager

    @contextmanager
    def _no_certificate():
        raise RuntimeError("No Tier B certificate is configured")
        yield  # pragma: no cover

    with (
        patch("apps.collectors.auth.tier_b_credential", _no_certificate),
        patch(
            "apps.collectors.health.service_principal_has_role",
            return_value=(True, "Global Reader is assigned."),
        ),
    ):
        outcomes = _probe_tier_b(tenant, {"exchange_compliance": 14})

    certificate = outcomes["exchange_certificate"]
    role = outcomes["exchange_directory_role"]

    assert certificate["is_reachable"] is False
    assert "certificate" in certificate["remediation"].lower()
    assert "Get-MgDirectoryRole" not in certificate["remediation"]
    assert certificate.get("missing_roles", []) == []

    # The role is fine and is reported as fine, independently.
    assert role["is_reachable"] is True
    assert role["remediation"] == ""


@pytest.mark.django_db
def test_role_failure_does_not_blame_the_certificate(tenant):
    from contextlib import contextmanager

    from apps.collectors.auth import TierBCredential

    @contextmanager
    def _certificate_ok():
        yield TierBCredential(kind="thumbprint", thumbprint="ABC")

    with (
        patch("apps.collectors.auth.tier_b_credential", _certificate_ok),
        patch(
            "apps.collectors.health.service_principal_has_role",
            return_value=(False, "Global Reader is not assigned."),
        ),
    ):
        outcomes = _probe_tier_b(tenant, {"exchange_compliance": 14})

    assert outcomes["exchange_certificate"]["is_reachable"] is True
    assert outcomes["exchange_directory_role"]["is_reachable"] is False
    assert "Get-MgDirectoryRole" in outcomes["exchange_directory_role"]["remediation"]
