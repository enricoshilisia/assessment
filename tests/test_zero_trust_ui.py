"""The Zero Trust results on screen: statuses, filters, pillars and quick wins.

Scores the weak tenant once, then renders the screens a consultant works from.
The report is tested separately; this guards the same facts in the UI.
"""

import pytest
from django.urls import reverse

from apps.core.models import FindingStatus
from apps.scoring import engine
from apps.scoring.engine import score_assessment

from .test_zero_trust import collect_all, weak_scenario, zero_trust, zt_assessment  # noqa: F401


@pytest.fixture
def scored(zt_assessment, zero_trust, monkeypatch):  # noqa: F811
    payloads = collect_all(zero_trust, weak_scenario(), monkeypatch)
    # P1 only: the P2 controls become "Not licensed", so every status appears.
    payloads["graph.subscribed_skus"] = {
        "skus": [{"enabled": 25, "service_plans": ["AAD_PREMIUM", "INTUNE_A", "ATP_ENTERPRISE"]}]
    }
    monkeypatch.setattr(engine, "current_payloads", lambda tenant: dict(payloads))
    score_assessment(zt_assessment)
    return zt_assessment


@pytest.fixture
def signed_in(client, admin_user):
    client.force_login(admin_user)
    return client


def _assess(client, assessment, **params):
    query = "&".join(f"{k}={v}" for k, v in {"assessment": assessment.pk, **params}.items())
    url = reverse("projects:assess", args=[assessment.engagement.reference])
    response = client.get(f"{url}?{query}")
    assert response.status_code == 200
    return response


def test_assess_tab_shows_every_status_pillar_and_quick_wins(signed_in, scored):
    response = _assess(signed_in, scored)
    body = response.content.decode()

    for label in ("Failed", "Investigate", "Not licensed", "Passed"):
        assert label in body, label
    assert "Quick wins" in body
    assert "By pillar" in body
    assert "Identity — privileged access" in body
    assert "Network — Azure network security" in body
    assert "Microsoft ZTA" in body

    statuses = {b["value"]: b["count"] for b in response.context["by_status"]}
    assert sum(statuses.values()) == response.context["control_total"] >= 110
    assert statuses[FindingStatus.NOT_LICENSED] > 0


def test_findings_are_in_review_order(signed_in, scored):
    findings = list(_assess(signed_in, scored).context["findings"])
    ranks = [
        [
            FindingStatus.FAILED,
            FindingStatus.INVESTIGATE,
            FindingStatus.NOT_LICENSED,
            FindingStatus.NOT_ASSESSED,
            FindingStatus.PASSED,
        ].index(f.status)
        for f in findings
    ]
    assert ranks == sorted(ranks)
    # Severity is text; the old ordering put "medium" above "critical".
    assert findings[0].final_severity == "critical"


def test_status_filter_narrows_to_that_status(signed_in, scored):
    findings = _assess(signed_in, scored, status="investigate").context["findings"]
    assert findings and all(f.status == FindingStatus.INVESTIGATE for f in findings)


def test_pillar_filter_narrows_to_that_pillar(signed_in, scored):
    row = _assess(signed_in, scored).context["pillar_rows"][0]
    findings = _assess(signed_in, scored, pillar=row["pk"]).context["findings"]
    assert findings and all(f.control.pillar_id == row["pk"] for f in findings)


def test_quick_wins_are_serious_cheap_failures(signed_in, scored):
    wins = _assess(signed_in, scored).context["quick_wins"]
    assert wins
    for finding in wins:
        assert finding.status == FindingStatus.FAILED
        assert finding.final_severity in ("critical", "high")
        assert finding.control.implementation_cost == "low"


def test_findings_screen_offers_a_conclusion_only_where_one_is_possible(signed_in, scored):
    response = signed_in.get(
        f"{reverse('findings:list')}?assessment={scored.pk}&status=investigate"
    )
    body = response.content.decode()
    assert "Record conclusion" in body
    # The assessment filter survives the next filter change.
    assert f'name="assessment" value="{scored.pk}"' in body

    unlicensed = signed_in.get(
        f"{reverse('findings:list')}?assessment={scored.pk}&status=not_licensed"
    ).content.decode()
    assert "Not licensed" in unlicensed
    assert "Override score" not in unlicensed and "Record conclusion" not in unlicensed


def test_recording_a_conclusion_settles_an_investigate_finding(signed_in, scored):
    finding = scored.findings.filter(status=FindingStatus.INVESTIGATE).first()
    signed_in.post(
        reverse("findings:override_score", args=[finding.pk]),
        {"score": "100", "severity": "info", "reason": "Splunk ingests Entra logs; confirmed."},
        HTTP_REFERER="/",
    )
    finding.refresh_from_db()
    assert finding.status == FindingStatus.PASSED
    assert finding.final_score == 100
