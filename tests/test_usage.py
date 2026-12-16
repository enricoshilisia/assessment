"""Licence position and usage reconciliation.

The expensive failure here is not a crash — it is a plausible wrong number in a
renewal report. A seat wrongly listed as reclaimable costs the customer a
mailbox; one wrongly protected costs them money. Both look identical in a
passing test suite unless the rules are asserted directly.
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.collectors.models import CollectionRun, CollectorResult, ResultStatus
from apps.usage.models import BlockReason, ReclaimCategory, SkuPosition, UsageRun, UserUsage
from apps.usage.services import (
    DORMANT_DAYS,
    build_usage_run,
    reclaim_candidates,
    recompute_savings,
    summarise,
)


def _date(days_ago: int) -> str:
    return (timezone.now().date() - timedelta(days=days_ago)).strftime("%Y-%m-%d")


def _stamp(days_ago: int) -> str:
    return (timezone.now() - timedelta(days=days_ago)).isoformat()


@pytest.fixture
def collection_run(db, tenant, consultant):
    return CollectionRun.objects.create(
        tenant=tenant,
        status="complete",
        started_at=timezone.now(),
        finished_at=timezone.now(),
        triggered_by=consultant,
    )


def _result(run, key, payload, status=ResultStatus.OK):
    return CollectorResult.objects.create(
        run=run,
        collector_key=key,
        service="graph",
        auth_tier="a",
        status=status,
        payload=payload,
    )


@pytest.fixture
def populated_run(collection_run):
    """A tenant with one active user, one dormant, one disabled and one on hold."""
    _result(collection_run, "usage.pseudonymisation", {"names_concealed": False})
    _result(
        collection_run,
        "usage.user_licences",
        {
            "sign_in_data_available": True,
            "users": [
                {
                    "upn": "active@kenchic.co.ke",
                    "display_name": "Active User",
                    "account_enabled": True,
                    "licence_count": 1,
                    "sku_names": ["SPE_E3"],
                    "last_sign_in": _stamp(2),
                    "created_at": _stamp(400),
                },
                {
                    "upn": "dormant@kenchic.co.ke",
                    "display_name": "Dormant User",
                    "account_enabled": True,
                    "licence_count": 1,
                    "sku_names": ["SPE_E3"],
                    "last_sign_in": _stamp(200),
                    "created_at": _stamp(400),
                },
                {
                    "upn": "disabled@kenchic.co.ke",
                    "display_name": "Disabled User",
                    "account_enabled": False,
                    "licence_count": 1,
                    "sku_names": ["SPE_E3"],
                    "last_sign_in": _stamp(300),
                    "created_at": _stamp(400),
                },
                {
                    "upn": "onhold@kenchic.co.ke",
                    "display_name": "Legal Hold User",
                    "account_enabled": True,
                    "licence_count": 1,
                    "sku_names": ["SPE_E3"],
                    "last_sign_in": _stamp(250),
                    "created_at": _stamp(400),
                },
            ],
        },
    )
    _result(
        collection_run,
        "usage.office365_active_users",
        {
            "users": [
                {
                    "upn": "active@kenchic.co.ke",
                    "has_licence": True,
                    "last_activity": {"exchange": _date(1), "teams": _date(3)},
                },
                {
                    "upn": "dormant@kenchic.co.ke",
                    "has_licence": True,
                    "last_activity": {"exchange": _date(200)},
                },
            ]
        },
    )
    _result(
        collection_run,
        "mailbox.inventory",
        {
            "mailboxes": [
                {
                    "upn": "onhold@kenchic.co.ke",
                    "mailbox_type": "UserMailbox",
                    "litigation_hold": True,
                    "storage_used_bytes": 5 * 1024**3,
                    "prohibit_send_receive_quota_bytes": 50 * 1024**3,
                },
                {
                    "upn": "active@kenchic.co.ke",
                    "mailbox_type": "UserMailbox",
                    "litigation_hold": False,
                    "storage_used_bytes": 2 * 1024**3,
                    "prohibit_send_receive_quota_bytes": 50 * 1024**3,
                },
            ]
        },
    )
    _result(
        collection_run,
        "mailbox.holds",
        {"protected_upns": ["onhold@kenchic.co.ke"]},
    )
    _result(
        collection_run,
        "graph.subscribed_skus",
        {
            "skus": [
                {
                    "sku_id": "sku-e3",
                    "sku_part_number": "SPE_E3",
                    "enabled": 10,
                    "consumed": 4,
                }
            ]
        },
    )
    return build_usage_run(collection_run)


# --------------------------------------------------------------------------
# Classification
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_active_user_is_not_a_candidate(populated_run):
    user = populated_run.users.get(upn="active@kenchic.co.ke")
    assert user.reclaim_category == ReclaimCategory.NONE
    assert not user.is_reclaimable


@pytest.mark.django_db
def test_dormant_user_is_flagged(populated_run):
    user = populated_run.users.get(upn="dormant@kenchic.co.ke")
    assert user.reclaim_category == ReclaimCategory.DORMANT
    assert user.days_inactive >= DORMANT_DAYS
    assert user.is_reclaimable


@pytest.mark.django_db
def test_disabled_account_outranks_dormancy(populated_run):
    """A disabled account is the safest reclaim and is categorised as such."""
    user = populated_run.users.get(upn="disabled@kenchic.co.ke")
    assert user.reclaim_category == ReclaimCategory.DISABLED
    assert user.is_reclaimable


@pytest.mark.django_db
def test_litigation_hold_blocks_reclaim(populated_run):
    """The rule that turns a cost saving into a legal incident when wrong."""
    user = populated_run.users.get(upn="onhold@kenchic.co.ke")
    assert user.reclaim_category == ReclaimCategory.DORMANT
    assert user.block_reason == BlockReason.LITIGATION_HOLD
    assert not user.is_reclaimable

    assert all(c.upn != "onhold@kenchic.co.ke" for c in reclaim_candidates(populated_run))


@pytest.mark.django_db
def test_candidates_are_ordered_safest_first(populated_run):
    candidates = reclaim_candidates(populated_run)
    assert candidates[0].reclaim_category == ReclaimCategory.DISABLED


@pytest.mark.django_db
def test_recently_created_account_is_protected(collection_run):
    """A new starter has not had a fair chance to show activity."""
    _result(
        collection_run,
        "usage.user_licences",
        {
            "users": [
                {
                    "upn": "newjoiner@kenchic.co.ke",
                    "account_enabled": True,
                    "licence_count": 1,
                    "sku_names": ["SPE_E3"],
                    "last_sign_in": None,
                    "created_at": _stamp(5),
                }
            ]
        },
    )
    run = build_usage_run(collection_run)
    user = run.users.get(upn="newjoiner@kenchic.co.ke")
    assert user.block_reason == BlockReason.RECENTLY_CREATED
    assert not user.is_reclaimable


@pytest.mark.django_db
def test_group_assigned_licence_is_protected(collection_run):
    """Removing it on the user is undone by the next Entra reconciliation."""
    _result(
        collection_run,
        "usage.user_licences",
        {
            "users": [
                {
                    "upn": "grouped@kenchic.co.ke",
                    "account_enabled": True,
                    "licence_count": 1,
                    "sku_names": ["SPE_E3"],
                    "group_assigned": True,
                    "last_sign_in": _stamp(300),
                    "created_at": _stamp(500),
                }
            ]
        },
    )
    run = build_usage_run(collection_run)
    assert run.users.get(upn="grouped@kenchic.co.ke").block_reason == BlockReason.GROUP_ASSIGNED


@pytest.mark.django_db
def test_unlicensed_user_is_never_a_candidate(collection_run):
    """There is no seat to reclaim, however inactive the account is."""
    _result(
        collection_run,
        "usage.user_licences",
        {
            "users": [
                {
                    "upn": "nolicence@kenchic.co.ke",
                    "account_enabled": False,
                    "licence_count": 0,
                    "sku_names": [],
                    "last_sign_in": _stamp(900),
                }
            ]
        },
    )
    run = build_usage_run(collection_run)
    assert run.users.get(upn="nolicence@kenchic.co.ke").reclaim_category == ReclaimCategory.NONE


# --------------------------------------------------------------------------
# Provenance and gaps
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_unauthorised_collector_is_recorded_not_ignored(collection_run):
    """Rule 3: never a silent gap."""
    _result(collection_run, "usage.user_licences", {"users": []})
    _result(
        collection_run,
        "mailbox.holds",
        None,
        status=ResultStatus.UNAUTHORISED,
    )
    run = build_usage_run(collection_run)

    collectors = [note["collector"] for note in run.coverage_notes]
    assert "mailbox.holds" in collectors
    note = next(n for n in run.coverage_notes if n["collector"] == "mailbox.holds")
    assert "hold" in note["impact"].lower()


@pytest.mark.django_db
def test_concealed_names_are_surfaced(collection_run):
    """Per-user rows are meaningless when the tenant anonymises reports."""
    _result(collection_run, "usage.pseudonymisation", {"names_concealed": True})
    _result(collection_run, "usage.user_licences", {"users": []})

    run = build_usage_run(collection_run)
    assert run.names_concealed
    assert not run.is_attributable


@pytest.mark.django_db
def test_missing_activity_signal_is_not_zero_days(collection_run):
    """None must not collapse to 0, which would read as "active today"."""
    _result(
        collection_run,
        "usage.user_licences",
        {
            "users": [
                {
                    "upn": "nosignal@kenchic.co.ke",
                    "account_enabled": True,
                    "licence_count": 1,
                    "sku_names": ["SPE_E3"],
                    "last_sign_in": None,
                    "created_at": _stamp(500),
                }
            ]
        },
    )
    run = build_usage_run(collection_run)
    assert run.users.get(upn="nosignal@kenchic.co.ke").days_inactive is None


@pytest.mark.django_db
def test_graph_storage_wins_over_sidecar_and_records_its_source(collection_run):
    """Provenance is never lost, even where two collectors agree to differ."""
    _result(
        collection_run,
        "usage.user_licences",
        {"users": [{"upn": "u@kenchic.co.ke", "licence_count": 1, "account_enabled": True}]},
    )
    _result(
        collection_run,
        "usage.mailbox_storage",
        {"mailboxes": [{"upn": "u@kenchic.co.ke", "storage_used_bytes": 7}]},
    )
    _result(
        collection_run,
        "mailbox.inventory",
        {"mailboxes": [{"upn": "u@kenchic.co.ke", "storage_used_bytes": 999}]},
    )

    run = build_usage_run(collection_run)
    user = run.users.get(upn="u@kenchic.co.ke")
    assert user.mailbox_size_bytes == 7
    assert user.sources["mailbox_size"] == "usage.mailbox_storage"


# --------------------------------------------------------------------------
# Licence position and pricing
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_sku_position_counts_purchased_assigned_and_reclaimable(populated_run):
    sku = populated_run.skus.get(sku_part_number="SPE_E3")
    assert sku.purchased == 10
    assert sku.assigned == 4
    assert sku.unassigned == 6
    assert sku.reclaimable == 2  # dormant + disabled; the held mailbox is excluded


@pytest.mark.django_db
def test_unpriced_sku_yields_no_saving(populated_run):
    """Never a fabricated figure. Rule 10 in spirit: no price, no number."""
    sku = populated_run.skus.get(sku_part_number="SPE_E3")
    assert sku.annual_saving is None

    run = recompute_savings(populated_run)
    assert run.estimated_annual_saving is None

    assert "SPE_E3" in summarise(run)["unpriced_skus"]


@pytest.mark.django_db
def test_priced_sku_totals_reclaimable_and_unassigned(populated_run, consultant):
    from apps.usage.services import price_sku

    sku = populated_run.skus.get(sku_part_number="SPE_E3")
    price_sku(sku, unit_price=10, currency="USD", user=consultant)

    run = recompute_savings(populated_run)
    # (2 reclaimable + 6 unassigned) * 10 * 12
    assert run.estimated_annual_saving == 960
    assert sku.priced_by == consultant


@pytest.mark.django_db
def test_rebuilding_replaces_rather_than_duplicates(collection_run):
    _result(
        collection_run,
        "usage.user_licences",
        {"users": [{"upn": "u@kenchic.co.ke", "licence_count": 1, "account_enabled": True}]},
    )
    build_usage_run(collection_run)
    build_usage_run(collection_run)

    assert UsageRun.objects.filter(collection_run=collection_run).count() == 1
    assert UserUsage.objects.filter(upn="u@kenchic.co.ke").count() == 1


# --------------------------------------------------------------------------
# Separation from scoring
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_usage_run_creates_no_findings(populated_run):
    """The architectural boundary, asserted rather than assumed.

    A licence utilisation figure must never move a compliance score.
    """
    from apps.findings.models import Finding

    assert Finding.objects.count() == 0


# --------------------------------------------------------------------------
# Workbook
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_workbook_builds_with_expected_sheets(populated_run):
    from io import BytesIO

    from openpyxl import load_workbook

    from apps.usage.exports import build_usage_workbook

    workbook = load_workbook(BytesIO(build_usage_workbook(populated_run)))
    assert "Summary" in workbook.sheetnames
    assert "Reclaim Candidates" in workbook.sheetnames
    assert "Coverage" in workbook.sheetnames


@pytest.mark.django_db
def test_workbook_excludes_held_mailboxes_from_reclaim_sheet(populated_run):
    """The held user must not appear on the sheet a consultant acts from."""
    from io import BytesIO

    from openpyxl import load_workbook

    from apps.usage.exports import build_usage_workbook

    workbook = load_workbook(BytesIO(build_usage_workbook(populated_run)))
    sheet = workbook["Reclaim Candidates"]
    values = {cell.value for row in sheet.iter_rows() for cell in row}

    assert "onhold@kenchic.co.ke" not in values
    assert "dormant@kenchic.co.ke" in values


@pytest.mark.django_db
def test_report_context_never_invents_a_price(populated_run):
    from apps.usage.reporting import build_context

    context = build_context(populated_run)
    assert context["estimated_annual_saving"] == "Not priced"
    assert context["is_priced"] is False


@pytest.mark.django_db
def test_report_methodology_states_the_dormancy_threshold(populated_run):
    """A customer asked to drop seats will ask how inactive was decided."""
    from apps.usage.reporting import build_context

    methodology = build_context(populated_run)["methodology"]
    assert str(DORMANT_DAYS) in methodology
    assert "litigation" in methodology.lower()


@pytest.mark.django_db
def test_sku_position_is_unique_per_run(populated_run):
    """Two rows for one SKU would double-count the seats and the saving."""
    from django.db import IntegrityError

    with pytest.raises(IntegrityError):
        SkuPosition.objects.create(run=populated_run, sku_id="sku-e3", sku_part_number="SPE_E3")


# --------------------------------------------------------------------------
# Views
# --------------------------------------------------------------------------


@pytest.fixture
def signed_in(client, admin_user):
    client.force_login(admin_user)
    return client


@pytest.mark.django_db
def test_run_detail_renders(signed_in, populated_run):
    from django.urls import reverse

    response = signed_in.get(reverse("usage:run_detail", args=[populated_run.pk]))
    assert response.status_code == 200
    assert b"Licence position" in response.content


@pytest.mark.django_db
def test_user_table_partial_filters(signed_in, populated_run):
    from django.urls import reverse

    url = reverse("usage:user_table", args=[populated_run.pk])
    response = signed_in.get(url, {"q": "dormant"})
    assert response.status_code == 200
    assert b"dormant@kenchic.co.ke" in response.content
    assert b"active@kenchic.co.ke" not in response.content


@pytest.mark.django_db
def test_workbook_downloads_as_xlsx(signed_in, populated_run):
    from django.urls import reverse

    response = signed_in.get(reverse("usage:workbook", args=[populated_run.pk]))
    assert response.status_code == 200
    assert "spreadsheetml" in response["Content-Type"]
    assert response["Content-Disposition"].startswith("attachment")


@pytest.mark.django_db
def test_word_report_downloads(signed_in, populated_run):
    """Exercises the no-template fallback path end to end."""
    from django.urls import reverse

    response = signed_in.get(reverse("usage:report", args=[populated_run.pk]))
    assert response.status_code == 200
    assert response["Content-Disposition"].endswith('.docx"')


@pytest.mark.django_db
def test_usage_views_require_authentication(client, populated_run):
    from django.urls import reverse

    response = client.get(reverse("usage:run_detail", args=[populated_run.pk]))
    assert response.status_code in (302, 403)


# --------------------------------------------------------------------------
# Runner integration
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_usage_is_not_a_global_nav_group(signed_in, populated_run):
    """A licence position belongs to one project, not a cross-customer list.

    It reaches consultants through the project's Usage tab. A rail entry would
    put it back where the code lives rather than where the work happens.
    """
    from django.urls import reverse

    response = signed_in.get(reverse("engagements:list"))
    assert b"Usage and licensing" not in response.content


@pytest.mark.django_db
def test_usage_pages_highlight_projects_in_the_rail(signed_in, populated_run):
    """Usage is a project tab, so its rail entry is Projects."""
    from django.urls import reverse

    response = signed_in.get(reverse("usage:run_list"))
    assert response.context["nav_item"] == "projects"


@pytest.mark.django_db
def test_collection_run_links_to_its_licence_position(signed_in, populated_run):
    """A consultant on a run must be able to reach the usage report from it."""
    from django.urls import reverse

    collection_run = populated_run.collection_run
    response = signed_in.get(reverse("collectors:run_detail", args=[collection_run.pk]))
    assert reverse("usage:run_detail", args=[populated_run.pk]).encode() in response.content


@pytest.mark.django_db
def test_collection_run_without_usage_shows_no_licence_link(signed_in, collection_run):
    """A link to an empty licence position is worse than no link.

    Asserts on the URL rather than the label: "Licence position" is also the
    nav rail's wording and appears on every page.
    """
    from django.urls import reverse

    _result(collection_run, "graph.organization", {"found": True})
    response = signed_in.get(reverse("collectors:run_detail", args=[collection_run.pk]))
    assert b"/usage/1/" not in response.content
    assert not collection_run.usage_runs.exists()


@pytest.mark.django_db
def test_collection_without_usage_collectors_builds_no_usage_run(collection_run):
    """A security-only collection must not produce an empty licence report."""
    from apps.collectors.runner import _build_usage_run

    _result(collection_run, "graph.organization", {"found": True})
    _build_usage_run(collection_run)

    assert not UsageRun.objects.filter(collection_run=collection_run).exists()


@pytest.mark.django_db
def test_usage_build_failure_does_not_propagate(collection_run, monkeypatch):
    """A usage failure must never cost a collection run its evidence."""
    from apps.collectors import runner

    _result(collection_run, "usage.user_licences", {"users": []})

    def boom(*args, **kwargs):
        raise RuntimeError("payload shape changed")

    monkeypatch.setattr("apps.usage.services.build_usage_run", boom)
    runner._build_usage_run(collection_run)  # must not raise
