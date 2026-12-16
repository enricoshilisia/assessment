"""Data quality conflict detection. BUILD_PLAN §5.8.

The runbook (§3.6) records real observations from the field: SharePoint site
count reported as 0, 10 and 200 within a single run; Copilot service plans
showing 0 assigned users despite active licences; total user count including
service and disabled accounts.

When two endpoints disagree the platform raises a flag rather than silently
choosing. The report surfaces these in a verification annex.
"""

from __future__ import annotations

import logging

from .models import CollectionRun, DataQualityFlag, ResultStatus

logger = logging.getLogger(__name__)


def _payloads(run: CollectionRun) -> dict[str, dict]:
    return {
        result.collector_key: result.payload
        for result in run.results.filter(status=ResultStatus.OK)
        if isinstance(result.payload, dict)
    }


def detect_conflicts(run: CollectionRun) -> list[DataQualityFlag]:
    """Run every cross-check and record what disagrees."""
    payloads = _payloads(run)
    flags: list[DataQualityFlag] = []
    for check in (_check_sharepoint_site_count, _check_copilot_seats, _check_user_counts):
        try:
            flag = check(run, payloads)
        except Exception:
            logger.exception("Quality check %s failed on run %s", check.__name__, run.pk)
            continue
        if flag:
            flags.append(flag)
    return flags


def _check_sharepoint_site_count(run, payloads) -> DataQualityFlag | None:
    """The 0 / 10 / 200 problem (ASSESSMENT_RUNBOOK §3.6)."""
    sources = {}
    usage = payloads.get("usage.sharepoint") or {}
    if (count := usage.get("site_count")) is not None:
        sources["usage.sharepoint (getSharePointSiteUsageDetail)"] = count
    org = payloads.get("graph.sharepoint_sites") or {}
    if (count := org.get("site_count")) is not None:
        sources["graph.sharepoint_sites (/sites)"] = count

    distinct = {v for v in sources.values() if v is not None}
    if len(distinct) < 2:
        return None

    return DataQualityFlag.objects.create(
        run=run,
        description=(
            "SharePoint site count differs between sources. Verify in the SharePoint "
            "admin centre before quoting this figure in a client-facing document."
        ),
        values=sources,
        severity="warning",
    )


def _check_copilot_seats(run, payloads) -> DataQualityFlag | None:
    """Service plans may report 0 assigned users despite active licences."""
    plans = payloads.get("copilot.service_plans") or {}
    purchased = plans.get("purchased_seats")
    assigned = plans.get("assigned_seats")
    if not purchased or assigned is None or assigned > 0:
        return None

    return DataQualityFlag.objects.create(
        run=run,
        description=(
            "Copilot licences are purchased but the service plan reports zero assigned "
            "users. This is a known reporting discrepancy — check assigned versus "
            "available seats in the Microsoft 365 admin centre before reporting adoption."
        ),
        values={"purchased_seats": purchased, "assigned_seats": assigned},
        severity="warning",
    )


def _check_user_counts(run, payloads) -> DataQualityFlag | None:
    """Total user count includes service and disabled accounts; mailboxes will be lower."""
    org = payloads.get("graph.organization") or {}
    exchange = payloads.get("usage.exchange") or {}
    total_users = org.get("user_count")
    mailboxes = exchange.get("active_mailboxes")
    if total_users is None or mailboxes is None or total_users <= mailboxes:
        return None

    gap = total_users - mailboxes
    # A small gap is normal and not worth a flag; a large one distorts every
    # percentage in the report and must be called out.
    if gap / total_users < 0.15:
        return None

    return DataQualityFlag.objects.create(
        run=run,
        description=(
            f"Directory user count ({total_users}) exceeds active mailboxes ({mailboxes}) "
            f"by {gap}. The directory total includes service and disabled accounts. "
            f"Percentages computed against the directory total will understate coverage."
        ),
        values={"directory_users": total_users, "active_mailboxes": mailboxes, "gap": gap},
        severity="info",
    )
