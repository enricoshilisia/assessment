"""Digital sovereignty framework — BUILD_PLAN Phase 8.

Exit criterion: "run the sovereignty assessment for a Kenyan and a Tanzanian
customer with identical technical estates, and confirm the reports differ
correctly in their legal findings." That is the last test in this file. The
rest prove the framework reads real collector output, that assertions reach
scoring, and that unverified law never reaches a finding.
"""

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.core.management import call_command

from apps.catalog.models import Control
from apps.catalog.services import import_framework
from apps.collectors.azure import sovereignty as azure_sovereignty
from apps.collectors.azure.base import AzureCollector
from apps.collectors.microsoft import power_platform
from apps.collectors.models import CollectionRun
from apps.collectors.registry import autodiscover, get_collector, registered_keys
from apps.core.models import EvidenceSource, FindingStatus, Severity
from apps.engagements.models import Assessment, Engagement
from apps.evidence.models import ConsultantAssertion
from apps.jurisdictions.models import JurisdictionRequirement, Regulation
from apps.scoring import engine
from apps.scoring.engine import score_assessment, score_control

from .test_zero_trust import FakeGraph, _iso, _values

YAML_PATH = Path(settings.BASE_DIR) / "frameworks" / "sovereignty.yaml"
GLOBAL_ADMIN_ROLE = {"id": "r1", "displayName": "Global Administrator"}


@pytest.fixture(scope="module", autouse=True)
def discovered():
    autodiscover()


@pytest.fixture
def sovereignty(db):
    call_command("seed_taxonomy", verbosity=0)
    return import_framework(YAML_PATH.read_text(encoding="utf-8"))


class CountingGraph(FakeGraph):
    def count(self, path, *, params=None):
        return len(self.get(path).get("value", []))


def _tenant(iso2):
    return SimpleNamespace(
        customer=SimpleNamespace(country=SimpleNamespace(iso2=iso2)),
        primary_domain="contoso.com",
    )


def _assertions(answer: str) -> dict:
    payload = {
        "answer": answer,
        "is_yes": answer == "yes",
        "is_no": answer == "no",
        "is_unknown": answer in ("", "unknown"),
        "detail": "Stated in workshop.",
        "as_of": "2026-11-26",
    }
    return {f"assertion.{key}": dict(payload) for key, _ in ConsultantAssertion.FIELDS}


# --------------------------------------------------------------------------
# Simulated estates
# --------------------------------------------------------------------------


def estate(kind: str) -> dict:
    """Two estates: a Kenyan one hosted abroad with defaults, and a well-run South African one."""
    weak = kind == "weak"
    home = "KE" if weak else "ZA"
    region = "westeurope" if weak else "southafricanorth"
    sub = "/subscriptions/sub1/providers"
    server = "/subscriptions/sub1/resourceGroups/db/providers/Microsoft.Sql/servers/sql1"
    account = (
        "/subscriptions/sub1/resourceGroups/ai/providers/Microsoft.CognitiveServices/accounts/aoai"
    )

    members = [
        {
            "id": "a1",
            "userPrincipalName": "admin@contoso.com",
            "@odata.type": "#microsoft.graph.user",
        }
    ]
    if weak:
        members.append(
            {
                "id": "g1",
                "userPrincipalName": "msp_partner.com#EXT#@contoso.onmicrosoft.com",
                "@odata.type": "#microsoft.graph.user",
            }
        )
    graph = {
        "/organization": _values(
            {"displayName": "Contoso", "countryLetterCode": "GB" if weak else "ZA"}
        ),
        "/users": _values({"id": "u1"}),
        "/directoryRoles": _values(GLOBAL_ADMIN_ROLE),
        "/directoryRoles/r1/members": _values(*members),
        "/users/a1": {"userType": "Member"},
        "/users/g1": {"userType": "Guest"},
        "/auditLogs/signIns": _values(
            {"location": {"countryOrRegion": "GB" if weak else "ZA"}, "createdDateTime": _iso(1)}
        ),
        "/domains": _values(
            {
                "id": "contoso.com",
                "isVerified": True,
                "authenticationType": "Federated" if weak else "Managed",
            }
        ),
        "/policies/crossTenantAccessPolicy/default": {},
        "/policies/crossTenantAccessPolicy/partners": _values(
            *([{"tenantId": "msp", "isServiceProvider": True}] if weak else [])
        ),
        "/oauth2PermissionGrants": _values(
            {
                "clientId": "c1",
                "consentType": "AllPrincipals" if weak else "Principal",
                "scope": "Mail.Read",
            }
        ),
    }
    arm = {
        f"{sub}/Microsoft.Sql/servers": [{"id": server, "name": "sql1", "location": region}],
        f"{server}/failoverGroups": [],
        f"{server}/databases": [
            {
                "name": "crm",
                "properties": {"currentBackupStorageRedundancy": "Geo" if weak else "Local"},
            }
        ],
        f"{sub}/Microsoft.RecoveryServices/vaults": [
            {
                "name": "rsv",
                "location": "northeurope" if weak else region,
                "properties": {
                    "redundancySettings": {
                        "standardTierStorageRedundancy": "GeoRedundant"
                        if weak
                        else "LocallyRedundant"
                    }
                },
            }
        ],
        f"{sub}/Microsoft.CognitiveServices/accounts": [
            {
                "id": account,
                "name": "aoai",
                "kind": "OpenAI",
                "location": "swedencentral" if weak else region,
            }
        ],
        f"{account}/deployments": [
            {"name": "gpt", "sku": {"name": "GlobalStandard" if weak else "Standard"}}
        ],
        f"{sub}/Microsoft.Network/expressRouteCircuits": (
            [
                {
                    "name": "er1",
                    "properties": {
                        "serviceProviderProperties": {
                            "serviceProviderName": "Liquid",
                            "peeringLocation": "Johannesburg",
                        }
                    },
                }
            ]
            if weak
            else []
        ),
    }
    environments = [
        {
            "name": "default",
            "location": "europe" if weak else "southafrica",
            "properties": {"displayName": "Default", "linkedEnvironmentMetadata": {"x": 1}},
        }
    ]
    # Collectors built on the Azure SDK clients rather than raw REST, given the
    # payload shape they produce.
    sdk_payloads = {
        "azure.resource_regions": {
            "total_resources": 40,
            "home_country": home,
            "resources_outside_home_country": 40 if weak else 0,
            "outside_home_country_pct": 100.0 if weak else 0.0,
        },
        "azure.storage_replication": {
            "total_accounts": 4,
            "geo_replicated": 2 if weak else 0,
            "cross_border_replicated": 2 if weak else 0,
        },
        "azure.storage_encryption": {
            "total_accounts": 4,
            "customer_managed_keys": 0 if weak else 4,
            "cmk_coverage_pct": 0 if weak else 100.0,
        },
        "azure.keyvault": {
            "vault_count": 2,
            "home_country": home,
            "without_purge_protection": 2 if weak else 0,
            "vaults_outside_home_country": 2 if weak else 0,
            "vaults_outside_home_country_names": ["kv1", "kv2"] if weak else [],
        },
    }
    sidecar = {
        "collect_purview.ps1": {
            "labels": [{"Name": "Secret", "Disabled": False, "HasDoubleKeyEncryption": not weak}],
        },
        "collect_exo_security.ps1": {
            "organization_config": {"CustomerLockBoxEnabled": not weak},
            "data_encryption_policies": [] if weak else [{"Name": "dep", "Enabled": True}],
            "m365_encryption_policies": [],
            "unavailable": [
                {"area": "data_encryption_policies"},
                {"area": "m365_encryption_policies"},
            ]
            if weak
            else [],
        },
    }
    return {
        "home": home,
        "graph": graph,
        "arm": arm,
        "environments": environments,
        "sdk": sdk_payloads,
        "sidecar": sidecar,
        "assertions": _assertions("no" if weak else "yes"),
    }


def collect(framework, data, monkeypatch) -> dict:
    from apps.collectors.powershell.runner import PowerShellCollector

    arm = data["arm"]
    monkeypatch.setattr(
        azure_sovereignty, "arm_list", lambda client, path, api, **kw: list(arm.get(path) or [])
    )
    monkeypatch.setattr(
        AzureCollector,
        "subscriptions_in_scope",
        staticmethod(lambda tenant: [SimpleNamespace(subscription_id="sub1", display_name="Prod")]),
    )
    monkeypatch.setattr(
        power_platform, "fetch_environments", lambda credential: data["environments"]
    )

    tenant = _tenant(data["home"])
    graph = CountingGraph(data["graph"])
    payloads = dict(data["assertions"])
    keys = set(
        Control.objects.filter(pillar__framework=framework).values_list("collector_key", flat=True)
    )
    for key in keys:
        if key.startswith("assertion.") or key in data["sdk"]:
            continue
        collector = get_collector(key)
        if isinstance(collector, PowerShellCollector):
            payloads[key] = collector.shape(data["sidecar"][collector.script])
        elif isinstance(
            collector, AzureCollector | power_platform.PowerPlatformEnvironmentsCollector
        ):
            payloads[key] = collector.collect(None, tenant)
        else:
            payloads[key] = collector.collect(graph, tenant)
    payloads.update(data["sdk"])
    return payloads


def statuses(framework, payloads) -> dict:
    return {
        c.code: (o["status"] if (o := score_control(c, payloads)) else None)
        for c in Control.objects.filter(pillar__framework=framework).prefetch_related(
            "scoring_rules"
        )
    }


# --------------------------------------------------------------------------
# Content
# --------------------------------------------------------------------------


def test_framework_has_six_pillars_every_control_mapped_and_bound(sovereignty):
    assert sovereignty.pillars.count() == 6
    assert sovereignty.unmapped_control_count == 0
    assert "Import warning" not in sovereignty.description
    assert "Microsoft partner" in sovereignty.report_disclosure

    controls = Control.objects.filter(pillar__framework=sovereignty)
    questions = {f"assertion.{key}" for key, _ in ConsultantAssertion.FIELDS}
    for control in controls:
        if control.evidence_source == EvidenceSource.ASSERTION:
            assert control.collector_key in questions, control.code
            assert control.assertion_prompt, control.code
        else:
            assert control.collector_key in registered_keys(), control.code


def test_every_control_evaluates_on_both_estates(sovereignty, monkeypatch):
    for kind in ("weak", "hardened"):
        result = statuses(sovereignty, collect(sovereignty, estate(kind), monkeypatch))
        assert None not in result.values(), {c: s for c, s in result.items() if s is None}


def test_a_well_run_in_country_estate_passes_everything(sovereignty, monkeypatch):
    result = statuses(sovereignty, collect(sovereignty, estate("hardened"), monkeypatch))
    assert all(s == FindingStatus.PASSED for s in result.values()), {
        c: s for c, s in result.items() if s != FindingStatus.PASSED
    }


#: Facts the APIs show but a consultant must judge.
WEAK_INVESTIGATES = {"SV-ID-03", "SV-ID-04", "SV-ID-05", "SV-IN-04", "SV-IN-06"}


def test_a_defaults_estate_hosted_abroad_fails_where_it_should(sovereignty, monkeypatch):
    result = statuses(sovereignty, collect(sovereignty, estate("weak"), monkeypatch))
    wrong = {
        code: status
        for code, status in result.items()
        if status
        != (FindingStatus.INVESTIGATE if code in WEAK_INVESTIGATES else FindingStatus.FAILED)
    }
    assert not wrong, wrong


def test_unknown_assertions_go_to_review_and_missing_ones_are_unassessed(sovereignty, monkeypatch):
    payloads = collect(sovereignty, estate("hardened"), monkeypatch)
    control = Control.objects.get(pillar__framework=sovereignty, code="SV-EX-01")

    payloads.update(_assertions("unknown"))
    assert score_control(control, payloads)["status"] == FindingStatus.INVESTIGATE

    payloads.pop("assertion.exit_rights")
    assert score_control(control, payloads) is None


# --------------------------------------------------------------------------
# Jurisdiction requirements
# --------------------------------------------------------------------------


@pytest.fixture
def launch_law(db, kenya, tanzania):
    call_command("seed_taxonomy", verbosity=0)
    call_command("seed_jurisdictions", verbosity=0)


def test_proposed_requirements_are_created_once_and_never_overwrite(launch_law):
    call_command("seed_jurisdiction_requirements", verbosity=0)
    rows = JurisdictionRequirement.objects.filter(country__iso2="KE")
    assert rows.exists()
    assert all(r.is_proposed and not r.is_mandatory for r in rows)
    assert all("PROPOSED" in r.obligation for r in rows)
    # Anchored to the Act, not the regulations made under it.
    assert {r.regulation.short_name for r in rows} == {"Data Protection Act 2019"}

    verified = rows.get(canonical__code="SOV-004")
    verified.is_proposed = False
    verified.obligation = "Reviewed wording."
    verified.save()

    call_command("seed_jurisdiction_requirements", verbosity=0)
    verified.refresh_from_db()
    assert verified.obligation == "Reviewed wording."
    assert not verified.is_proposed


def _sovereignty_assessment(framework, customer, tenant, country, consultant):
    engagement = Engagement.objects.create(
        customer=customer, title=f"Sovereignty {country.iso2}", country=country, lead=consultant
    )
    run = CollectionRun.objects.create(tenant=tenant, triggered_by=consultant)
    return Assessment.objects.create(
        engagement=engagement, framework=framework, tenant=tenant, collection_run=run
    )


def test_identical_estates_differ_only_by_verified_law(
    sovereignty, launch_law, customer, tenant, kenya, tanzania, consultant, monkeypatch
):
    """BUILD_PLAN Phase 8 exit criterion."""
    payloads = collect(sovereignty, estate("weak"), monkeypatch)
    monkeypatch.setattr(engine, "current_payloads", lambda t: dict(payloads))
    call_command("seed_jurisdiction_requirements", verbosity=0)

    # A reviewer verifies one Kenyan obligation. Tanzania's stay proposed.
    requirement = JurisdictionRequirement.objects.get(country=kenya, canonical__code="SOV-004")
    requirement.is_proposed = False
    requirement.is_mandatory = True
    requirement.obligation = "Reviewed obligation on cross-border replication."
    requirement.citation = "Test citation"
    requirement.save()
    Regulation.objects.filter(pk=requirement.regulation_id).update(last_verified=date.today())

    in_kenya = _sovereignty_assessment(sovereignty, customer, tenant, kenya, consultant)
    in_tanzania = _sovereignty_assessment(sovereignty, customer, tenant, tanzania, consultant)
    score_assessment(in_kenya)
    score_assessment(in_tanzania)

    ke = in_kenya.findings.get(control__code="SV-RS-02")
    tz = in_tanzania.findings.get(control__code="SV-RS-02")

    assert ke.final_severity == Severity.CRITICAL and ke.is_blocking
    assert "Reviewed obligation" in ke.jurisdiction_note
    assert tz.final_severity == Severity.HIGH and not tz.is_blocking
    assert tz.jurisdiction_note == ""  # proposed rows never reach a finding

    # Nowhere else did unverified law leak into either report.
    for finding in [*in_kenya.findings.all(), *in_tanzania.findings.all()]:
        assert "PROPOSED" not in finding.jurisdiction_note

    in_kenya.refresh_from_db()
    in_tanzania.refresh_from_db()
    assert in_kenya.verdict == "Not ready"
    assert in_tanzania.verdict != "Not ready"


def test_report_annex_lists_verified_obligations_and_only_counts_proposed(
    sovereignty, launch_law, customer, tenant, kenya, consultant, monkeypatch
):
    from apps.reporting.services import _jurisdiction_annex

    payloads = collect(sovereignty, estate("weak"), monkeypatch)
    monkeypatch.setattr(engine, "current_payloads", lambda t: dict(payloads))
    call_command("seed_jurisdiction_requirements", verbosity=0)
    JurisdictionRequirement.objects.filter(country=kenya, canonical__code="SOV-004").update(
        is_proposed=False, obligation="Reviewed obligation."
    )
    assessment = _sovereignty_assessment(sovereignty, customer, tenant, kenya, consultant)
    score_assessment(assessment)

    annex = _jurisdiction_annex(kenya, list(assessment.findings.all()))
    assert [o["control"] for o in annex["applied"]] == ["SOV-004"]
    assert annex["pending_count"] > 0
    assert all("PROPOSED" not in o["obligation"] for o in annex["applied"])
    assert any(r["short_name"] == "Data Protection Act 2019" for r in annex["regulations"])
