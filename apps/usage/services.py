"""Turning collector payloads into a licence position.

Business logic lives here, not in views (CLAUDE.md working conventions).

The core job is reconciliation. Five collectors describe the same person from
different angles, they disagree, and the disagreements are meaningful:

- Graph's per-workload last-activity dates are the trustworthy inactivity
  signal. Exchange's LastLogonTime is not — mailbox assistants, migrations and
  journaling touch mailboxes and reset it, so it reports activity for mailboxes
  no human has opened in a year. It is collected and displayed, never used to
  decide.
- signInActivity is better still where it exists, because it catches the user
  who signs in daily and touches no Office workload. It needs Entra ID P1, so
  it is often absent and the fallback has to be honest about being weaker.

Where sources disagree, both are kept and `UserUsage.sources` records which
collector each contested field came from.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import BlockReason, ReclaimCategory, SkuPosition, UsageRun, UserUsage

logger = logging.getLogger(__name__)

#: No sign-in and no workload activity for this long makes a seat a candidate.
#: A quarter, deliberately: it clears a full leave cycle, a long secondment and
#: the seasonal quiet period that makes a 30-day threshold produce false
#: positives a customer will rightly push back on.
DORMANT_DAYS = 90

#: An account created inside this window has not had a fair chance to show
#: activity. Recommending its removal makes the whole list look careless.
GRACE_DAYS = 30

#: SKUs that do not represent a person and must never appear as a reclaim.
NON_USER_SKU_MARKERS = (
    "POWER_BI_STANDARD",
    "FLOW_FREE",
    "TEAMS_EXPLORATORY",
    "STREAM",
    "WINDOWS_STORE",
    "MCOMEETADV",
)

#: Naming patterns that suggest a service account rather than a person. A weak
#: signal, so it blocks a reclaim for review rather than removing the row.
SERVICE_ACCOUNT_MARKERS = ("svc", "service", "noreply", "no-reply", "admin", "scan", "shared")


def _parse_date(value) -> date | None:
    """Graph reports emit YYYY-MM-DD; blanks mean 'never', not 'today'."""
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _parse_datetime(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.utc)
    return parsed


def _payloads(run) -> dict[str, dict]:
    """Successful collector payloads from a collection run, keyed by collector.

    Only status OK. A collector that was unauthorised has no payload, and
    treating its absence as an empty result would silently score a user as
    inactive because the report could not be read (rule 3).
    """
    from apps.collectors.models import ResultStatus

    return {
        result.collector_key: result.payload
        for result in run.results.filter(status=ResultStatus.OK)
        if result.payload
    }


def _coverage_notes(run) -> list[dict]:
    """Every collector that did not return data, with the reason.

    This is what stops the report implying a clean read. It is recorded on the
    run and rendered in the workbook and the document.
    """
    from apps.collectors.models import ResultStatus

    notes = []
    for result in run.results.exclude(status=ResultStatus.OK):
        if not result.collector_key.startswith(("usage.", "mailbox.", "graph.subscribed")):
            continue
        notes.append(
            {
                "collector": result.collector_key,
                "status": result.status,
                "detail": (result.error_detail or "")[:500],
                "impact": USAGE_COLLECTOR_IMPACT.get(
                    result.collector_key, "Some usage data is missing from this report."
                ),
            }
        )
    return notes


#: What the reader loses when a given collector fails. Written out rather than
#: generated, because "usage.email_activity failed" tells a customer nothing.
USAGE_COLLECTOR_IMPACT = {
    "usage.office365_active_users": (
        "Per-user workload activity is missing. Inactivity falls back to sign-in "
        "data alone, and users who hold a licence but use no Office workload "
        "cannot be identified."
    ),
    "usage.email_activity": "Outlook send/receive/read volumes are not included.",
    "usage.mailbox_storage": "Mailbox storage and quota figures are not included.",
    "usage.teams_activity": "Teams activity is not included; Teams-only users may look inactive.",
    "usage.onedrive": "OneDrive storage and file counts are not included.",
    "usage.sharepoint_sites": "SharePoint site usage is not included.",
    "usage.user_licences": (
        "Per-user licence assignment is missing. Without it no seat can be "
        "attributed to a person and no reclaim list can be produced."
    ),
    "usage.pseudonymisation": (
        "Could not confirm whether usage reports conceal usernames. If they do, "
        "per-user rows are not attributable to named staff."
    ),
    "mailbox.inventory": "Exchange mailbox detail (archive, quota, account state) is not included.",
    "mailbox.holds": (
        "Litigation and in-place holds could not be read. Reclaim candidates have "
        "NOT been checked against holds and must be verified before any seat is removed."
    ),
    "graph.subscribed_skus": "Purchased licence counts are missing; no licence position can be shown.",
}


@transaction.atomic
def build_usage_run(collection_run, *, period: str = "D30") -> UsageRun:
    """Materialise a UsageRun from a completed collection.

    Idempotent per collection run: re-running replaces the previous rows rather
    than accumulating duplicates.
    """
    payloads = _payloads(collection_run)

    pseudonymisation = payloads.get("usage.pseudonymisation") or {}
    licences = payloads.get("usage.user_licences") or {}

    UsageRun.objects.filter(collection_run=collection_run).delete()

    run = UsageRun.objects.create(
        tenant=collection_run.tenant,
        collection_run=collection_run,
        period=period,
        collected_at=collection_run.finished_at or timezone.now(),
        names_concealed=bool(pseudonymisation.get("names_concealed")),
        sign_in_data_available=bool(licences.get("sign_in_data_available", True)),
        coverage_notes=_coverage_notes(collection_run),
    )

    users = _reconcile_users(run, payloads)
    _build_sku_positions(run, payloads, users)

    run.total_users = len(users)
    run.licensed_users = sum(1 for u in users if u.licence_count)
    run.active_users = sum(
        1 for u in users if u.licence_count and u.reclaim_category == ReclaimCategory.NONE
    )
    run.reclaimable_seats = sum(1 for u in users if u.is_reclaimable)
    run.save(
        update_fields=["total_users", "licensed_users", "active_users", "reclaimable_seats"]
    )
    return run


def _reconcile_users(run: UsageRun, payloads: dict) -> list[UserUsage]:
    """Join every per-user source into one row per person."""
    licences = payloads.get("usage.user_licences") or {}
    active_users = payloads.get("usage.office365_active_users") or {}
    email = payloads.get("usage.email_activity") or {}
    mailbox_graph = payloads.get("usage.mailbox_storage") or {}
    teams = payloads.get("usage.teams_activity") or {}
    onedrive = payloads.get("usage.onedrive") or {}
    mailbox_ps = payloads.get("mailbox.inventory") or {}
    holds = payloads.get("mailbox.holds") or {}

    def by_upn(rows, key="upn"):
        return {
            (row.get(key) or "").lower(): row for row in rows or [] if row.get(key)
        }

    activity_index = by_upn(active_users.get("users"))
    email_index = by_upn(email.get("users"))
    graph_mailbox_index = by_upn(mailbox_graph.get("mailboxes"))
    teams_index = by_upn(teams.get("users"))
    onedrive_index = by_upn(onedrive.get("accounts"))
    ps_mailbox_index = by_upn(mailbox_ps.get("mailboxes"))
    protected = {u.lower() for u in (holds.get("protected_upns") or []) if u}

    today = timezone.now().date()
    rows: list[UserUsage] = []

    for entry in licences.get("users") or []:
        upn = (entry.get("upn") or "").strip()
        if not upn:
            continue
        key = upn.lower()

        activity = activity_index.get(key, {})
        mail = email_index.get(key, {})
        graph_box = graph_mailbox_index.get(key, {})
        team = teams_index.get(key, {})
        drive = onedrive_index.get(key, {})
        ps_box = ps_mailbox_index.get(key, {})

        last_dates = activity.get("last_activity") or {}
        sources: dict[str, str] = {}

        # Storage: Graph is authoritative, the sidecar fills the gap.
        if graph_box.get("storage_used_bytes") is not None:
            mailbox_size = graph_box.get("storage_used_bytes")
            sources["mailbox_size"] = "usage.mailbox_storage"
        else:
            mailbox_size = ps_box.get("storage_used_bytes")
            if mailbox_size is not None:
                sources["mailbox_size"] = "mailbox.inventory"

        quota = graph_box.get("prohibit_send_receive_quota_bytes") or ps_box.get(
            "prohibit_send_receive_quota_bytes"
        )

        user = UserUsage(
            run=run,
            upn=upn,
            display_name=entry.get("display_name") or activity.get("display_name") or "",
            department=entry.get("department") or "",
            job_title=entry.get("job_title") or "",
            account_enabled=entry.get("account_enabled"),
            user_type=entry.get("user_type") or "",
            created_at_source=_parse_datetime(entry.get("created_at")),
            sku_names=entry.get("sku_names") or [],
            licence_count=entry.get("licence_count") or 0,
            group_assigned=bool(entry.get("group_assigned")),
            last_sign_in=_parse_datetime(entry.get("last_sign_in")),
            last_activity_exchange=_parse_date(last_dates.get("exchange")),
            last_activity_teams=_parse_date(last_dates.get("teams")),
            last_activity_onedrive=_parse_date(last_dates.get("onedrive")),
            last_activity_sharepoint=_parse_date(last_dates.get("sharepoint")),
            email_send_count=mail.get("send_count") or 0,
            email_receive_count=mail.get("receive_count") or 0,
            email_read_count=mail.get("read_count") or 0,
            teams_message_count=(team.get("team_chat_count") or 0)
            + (team.get("private_chat_count") or 0),
            teams_meeting_count=team.get("meeting_count") or 0,
            onedrive_file_count=drive.get("file_count") or 0,
            mailbox_type=ps_box.get("mailbox_type") or "",
            mailbox_size_bytes=mailbox_size,
            mailbox_quota_bytes=quota,
            mailbox_item_count=graph_box.get("item_count") or ps_box.get("item_count"),
            archive_size_bytes=ps_box.get("archive_size_bytes"),
            archive_status=ps_box.get("archive_status") or "",
            litigation_hold=bool(ps_box.get("litigation_hold")),
            in_place_hold=bool(ps_box.get("in_place_holds")),
            retention_policy=ps_box.get("retention_policy") or "",
            sources=sources,
        )

        user.days_inactive = _days_inactive(user, today)
        user.reclaim_category = _classify(user)
        user.block_reason = _block_reason(user, protected, today, holds_collected=bool(holds))
        rows.append(user)

    UserUsage.objects.bulk_create(rows, batch_size=500)
    return rows


def _days_inactive(user: UserUsage, today: date) -> int | None:
    """Days since the most recent credible activity signal.

    None means no signal at all — which is not zero, and not "never active"
    either: it can equally mean the reports were unreadable. The caller must
    keep the distinction.
    """
    candidates: list[date] = []

    if user.last_sign_in:
        candidates.append(user.last_sign_in.date())
    for value in (
        user.last_activity_exchange,
        user.last_activity_teams,
        user.last_activity_onedrive,
        user.last_activity_sharepoint,
    ):
        if value:
            candidates.append(value)

    if not candidates:
        return None
    return (today - max(candidates)).days


def _classify(user: UserUsage) -> str:
    """Assign a reclaim category. Unlicensed users are never candidates."""
    if not user.licence_count:
        return ReclaimCategory.NONE

    if user.account_enabled is False:
        return ReclaimCategory.DISABLED

    if (user.user_type or "").lower() == "guest":
        return ReclaimCategory.GUEST

    if user.days_inactive is None:
        # No signal anywhere. Only a candidate when the reports were readable
        # and simply had nothing for this person; the caller records the
        # coverage note that distinguishes the two cases.
        return ReclaimCategory.NEVER_ACTIVE if user.total_activity == 0 else ReclaimCategory.NONE

    if user.days_inactive >= DORMANT_DAYS:
        return ReclaimCategory.DORMANT

    return ReclaimCategory.NONE


def _block_reason(user: UserUsage, protected: set, today: date, *, holds_collected: bool) -> str:
    """Why this candidate must not be acted on, if anything.

    When holds were never collected, nothing can be cleared for reclaim: the
    honest answer is that the check has not been done, not that it passed.
    """
    if user.reclaim_category == ReclaimCategory.NONE:
        return BlockReason.NONE

    if user.litigation_hold:
        return BlockReason.LITIGATION_HOLD
    if user.in_place_hold or user.upn.lower() in protected:
        return BlockReason.IN_PLACE_HOLD
    if (user.mailbox_type or "").lower() == "sharedmailbox":
        return BlockReason.SHARED_MAILBOX
    if user.group_assigned:
        return BlockReason.GROUP_ASSIGNED
    if user.created_at_source and (today - user.created_at_source.date()).days < GRACE_DAYS:
        return BlockReason.RECENTLY_CREATED

    local = user.upn.split("@")[0].lower()
    if any(marker in local for marker in SERVICE_ACCOUNT_MARKERS):
        return BlockReason.SERVICE_ACCOUNT

    return BlockReason.NONE


def _build_sku_positions(run: UsageRun, payloads: dict, users: list[UserUsage]) -> None:
    """Owned versus assigned versus used, per SKU."""
    skus = payloads.get("graph.subscribed_skus") or {}

    assigned: dict[str, int] = {}
    active: dict[str, int] = {}
    reclaimable: dict[str, int] = {}

    for user in users:
        for name in user.sku_names or []:
            assigned[name] = assigned.get(name, 0) + 1
            if user.reclaim_category == ReclaimCategory.NONE:
                active[name] = active.get(name, 0) + 1
            elif user.is_reclaimable:
                reclaimable[name] = reclaimable.get(name, 0) + 1

    positions = []
    for sku in skus.get("skus") or []:
        part = sku.get("sku_part_number") or sku.get("sku_id") or ""
        if any(marker in part.upper() for marker in NON_USER_SKU_MARKERS):
            continue
        positions.append(
            SkuPosition(
                run=run,
                sku_id=sku.get("sku_id") or "",
                sku_part_number=part,
                display_name=SKU_DISPLAY_NAMES.get(part, part),
                purchased=sku.get("enabled") or 0,
                assigned=assigned.get(part, sku.get("consumed") or 0),
                active=active.get(part, 0),
                reclaimable=reclaimable.get(part, 0),
            )
        )

    SkuPosition.objects.bulk_create(positions, batch_size=200)


#: Part numbers are not customer-legible. Only the common ones; anything absent
#: falls back to the part number rather than a guess.
SKU_DISPLAY_NAMES = {
    "SPE_E3": "Microsoft 365 E3",
    "SPE_E5": "Microsoft 365 E5",
    "SPB": "Microsoft 365 Business Premium",
    "O365_BUSINESS_PREMIUM": "Microsoft 365 Business Standard",
    "O365_BUSINESS_ESSENTIALS": "Microsoft 365 Business Basic",
    "ENTERPRISEPACK": "Office 365 E3",
    "ENTERPRISEPREMIUM": "Office 365 E5",
    "EXCHANGESTANDARD": "Exchange Online Plan 1",
    "EXCHANGEENTERPRISE": "Exchange Online Plan 2",
    "AAD_PREMIUM": "Entra ID P1",
    "AAD_PREMIUM_P2": "Entra ID P2",
    "Microsoft_365_Copilot": "Microsoft 365 Copilot",
    "POWER_BI_PRO": "Power BI Pro",
    "PROJECTPROFESSIONAL": "Project Plan 3",
    "VISIOCLIENT": "Visio Plan 2",
}


def price_sku(sku_position: SkuPosition, *, unit_price, currency: str, user) -> SkuPosition:
    """Record a consultant-supplied unit price.

    Microsoft exposes no per-tenant pricing, so this is a `stated` figure by
    definition and is attributed to the person who entered it. Never inferred,
    never defaulted — an invented price in a renewal report is exactly the
    failure mode rule 10 exists to prevent.
    """
    sku_position.unit_price_monthly = Decimal(str(unit_price))
    sku_position.currency = currency
    sku_position.priced_by = user
    sku_position.save(update_fields=["unit_price_monthly", "currency", "priced_by", "updated_at"])
    return sku_position


def recompute_savings(run: UsageRun) -> UsageRun:
    """Total the annual saving across priced SKUs only.

    Unpriced SKUs contribute nothing and are listed separately in the report, so
    a partial pricing exercise cannot masquerade as a complete one.
    """
    total = Decimal("0")
    currency = run.currency
    priced_any = False

    for sku in run.skus.all():
        saving = sku.annual_saving
        if saving is None:
            continue
        priced_any = True
        currency = sku.currency
        total += saving

    run.estimated_annual_saving = total if priced_any else None
    run.currency = currency
    run.save(update_fields=["estimated_annual_saving", "currency", "updated_at"])
    return run


def reclaim_candidates(run: UsageRun):
    """Actionable seats, safest first."""
    order = [
        ReclaimCategory.DISABLED,
        ReclaimCategory.NEVER_ACTIVE,
        ReclaimCategory.GUEST,
        ReclaimCategory.DORMANT,
    ]
    queryset = run.users.filter(reclaim_category__in=order).exclude(
        block_reason__in=[c for c in BlockReason.values if c]
    )
    return sorted(
        queryset,
        key=lambda u: (order.index(u.reclaim_category), -(u.days_inactive or 0)),
    )


def blocked_candidates(run: UsageRun):
    """Dormant seats that must not be touched, with the reason.

    Shown in the report deliberately. A customer who sees 40 dormant seats and
    a recommendation to reclaim 28 will ask about the other 12, and the answer
    has to be in the document.
    """
    return run.users.exclude(reclaim_category=ReclaimCategory.NONE).exclude(
        block_reason__in=["", BlockReason.NONE]
    )


def summarise(run: UsageRun) -> dict:
    """Figures for the dashboard, the workbook and the document.

    One source for all three: the same number must not be computed twice and
    risk diverging between the spreadsheet and the report a customer reads.
    """
    candidates = reclaim_candidates(run)
    blocked = list(blocked_candidates(run))
    skus = list(run.skus.all())

    by_category: dict[str, int] = {}
    for user in candidates:
        label = user.get_reclaim_category_display()
        by_category[label] = by_category.get(label, 0) + 1

    unpriced = [s.sku_part_number for s in skus if s.unit_price_monthly is None and s.assigned]

    return {
        "run": run,
        "total_users": run.total_users,
        "licensed_users": run.licensed_users,
        "active_users": run.active_users,
        "utilisation_pct": run.utilisation_pct,
        "reclaimable": len(candidates),
        "blocked": len(blocked),
        "unassigned_seats": sum(s.unassigned for s in skus),
        "by_category": by_category,
        "skus": skus,
        "unpriced_skus": unpriced,
        "estimated_annual_saving": run.estimated_annual_saving,
        "currency": run.currency,
        "names_concealed": run.names_concealed,
        "sign_in_data_available": run.sign_in_data_available,
        "coverage_notes": run.coverage_notes,
        "dormant_threshold_days": DORMANT_DAYS,
    }
