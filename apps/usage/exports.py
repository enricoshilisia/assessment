"""The licence and usage workbook.

The deliverable a customer actually manipulates: they will sort it, filter it
and argue with it, which is the point. openpyxl rather than Excel COM — no Excel
installation, and it runs on the Linux worker.

Styling comes from apps/reporting/exports.py so this matches every other CPS
spreadsheet. Deliberately not a re-implementation of that palette.

Sheet order follows how the conversation actually goes: the position first, then
what to do about it, then the caveats, then the raw per-user detail that backs
all of it up.
"""

from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font

from apps.reporting.exports import (
    BODY,
    INK_MUTED,
    MUTED_FONT,
    _prepare,
    _section,
    _sheet_name,
    _tile,
    _title_block,
    _write_table,
)

from .services import DORMANT_DAYS, blocked_candidates, reclaim_candidates, summarise

GB = 1024**3

OK_GREEN = "0E700E"
WARN_AMBER = "8A5700"
BAD_RED = "C50F1F"


def _gb(value) -> float | None:
    """Bytes to GB. None stays None — an unlimited quota is not zero."""
    if value is None:
        return None
    return round(value / GB, 2)


def _never(value):
    """Render a missing activity signal honestly.

    Blank would read as zero days and make a user who was never seen look like
    the most recently active person in the sheet.
    """
    return value if value is not None else "No signal"


def build_usage_workbook(run) -> bytes:
    """Return the .xlsx bytes for one usage run."""
    data = summarise(run)
    workbook = Workbook()
    used: set[str] = set()

    _summary_sheet(workbook.active, run, data, used)
    _licence_sheet(workbook.create_sheet(_sheet_name("Licence Position", used)), data)
    _reclaim_sheet(workbook.create_sheet(_sheet_name("Reclaim Candidates", used)), run, data)
    _blocked_sheet(workbook.create_sheet(_sheet_name("Excluded From Reclaim", used)), run)
    _users_sheet(workbook.create_sheet(_sheet_name("User Detail", used)), run)
    _mailbox_sheet(workbook.create_sheet(_sheet_name("Mailbox Detail", used)), run)
    _coverage_sheet(workbook.create_sheet(_sheet_name("Coverage", used)), data)

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# --------------------------------------------------------------------------
# Sheets
# --------------------------------------------------------------------------


def _summary_sheet(ws, run, data, used) -> None:
    ws.title = _sheet_name("Summary", used)
    _prepare(ws)

    row = _title_block(
        ws,
        f"{run.tenant} — Microsoft 365 usage and licence position",
        f"Collected {run.collected_at:%d %B %Y} · {run.period} activity window · "
        f"dormancy threshold {DORMANT_DAYS} days",
    )

    # The caveat goes above the numbers, not in a footnote. If names are
    # concealed the per-user sheets are unattributable and the reader has to
    # know that before reading anything else.
    if data["names_concealed"]:
        cell = ws.cell(
            row=row,
            column=2,
            value=(
                "⚠ This tenant conceals user names in usage reports. Per-user rows "
                "cannot be attributed to named staff. Clear 'Display concealed user, "
                "group, and site names in all reports' in the Microsoft 365 admin "
                "centre and re-run before using this for licence decisions."
            ),
        )
        cell.font = Font(name=BODY, size=10, bold=True, color=BAD_RED)
        row += 2

    if not data["sign_in_data_available"]:
        cell = ws.cell(
            row=row,
            column=2,
            value=(
                "Note: Entra sign-in data was unavailable, so inactivity is based on "
                "workload activity alone. A user who signs in but uses no Office "
                "workload may appear inactive."
            ),
        )
        cell.font = Font(name=BODY, size=10, color=WARN_AMBER)
        row += 2

    row = _section(ws, row, "Position")

    saving = data["estimated_annual_saving"]
    _tile(ws, row, 2, data["licensed_users"], "Licensed users")
    _tile(ws, row, 4, data["active_users"], "Active in window", accent=OK_GREEN)
    _tile(
        ws,
        row,
        6,
        data["reclaimable"],
        "Reclaimable seats",
        accent=BAD_RED if data["reclaimable"] else OK_GREEN,
    )
    _tile(ws, row, 8, f"{data['utilisation_pct']}%", "Utilisation")
    row += 3

    _tile(ws, row, 2, data["unassigned_seats"], "Purchased, never assigned")
    _tile(ws, row, 4, data["blocked"], "Dormant but protected", accent=WARN_AMBER)
    _tile(
        ws,
        row,
        6,
        f"{data['currency']} {saving:,.0f}" if saving is not None else "Not priced",
        "Estimated annual saving",
        accent=OK_GREEN if saving else INK_MUTED,
    )
    row += 4

    if data["by_category"]:
        row = _section(ws, row, "Reclaim candidates by reason")
        row = _write_table(
            ws,
            row,
            ["Reason", "Seats"],
            [[label, count] for label, count in sorted(data["by_category"].items())],
            widths=[46, 12],
            filter_on=False,
        )

    if data["unpriced_skus"]:
        # Rule 10 in spirit: an unpriced SKU contributes nothing to the total
        # rather than a plausible guess, and the reader is told which.
        cell = ws.cell(
            row=row,
            column=2,
            value=(
                "Not included in the saving above (no unit price recorded): "
                + ", ".join(data["unpriced_skus"])
            ),
        )
        cell.font = MUTED_FONT
        row += 2

    cell = ws.cell(
        row=row,
        column=2,
        value=(
            "Every figure in this workbook was read from the Microsoft 365 APIs at the "
            "collection time above. Unit prices are entered by a CPS consultant from the "
            "customer's agreement — Microsoft does not expose per-tenant pricing."
        ),
    )
    cell.font = MUTED_FONT


def _licence_sheet(ws, data) -> None:
    _prepare(ws)
    row = _title_block(
        ws, "Licence position by SKU", "Purchased against assigned against actually used"
    )

    rows = []
    for sku in data["skus"]:
        saving = sku.annual_saving
        rows.append(
            [
                sku.display_name,
                sku.sku_part_number,
                sku.purchased,
                sku.assigned,
                sku.unassigned,
                sku.active,
                sku.reclaimable,
                f"{sku.utilisation_pct}%" if sku.utilisation_pct is not None else "—",
                float(sku.unit_price_monthly) if sku.unit_price_monthly is not None else "Not priced",
                float(saving) if saving is not None else "Not priced",
                sku.renewal_date.strftime("%Y-%m-%d") if sku.renewal_date else "",
            ]
        )

    _write_table(
        ws,
        row,
        [
            "Product",
            "SKU",
            "Purchased",
            "Assigned",
            "Unassigned",
            "Active",
            "Reclaimable",
            "Utilisation",
            f"Unit price / month ({data['currency']})",
            f"Annual saving ({data['currency']})",
            "Renewal",
        ],
        rows,
        widths=[30, 26, 12, 11, 12, 10, 13, 12, 20, 20, 12],
    )


def _reclaim_sheet(ws, run, data) -> None:
    _prepare(ws)
    row = _title_block(
        ws,
        "Reclaim candidates",
        f"Safest first. Seats with a blocking reason are on the next sheet, not here. "
        f"Dormant means no activity for {DORMANT_DAYS}+ days.",
    )

    rows = [
        [
            user.upn,
            user.display_name,
            user.department,
            ", ".join(user.sku_names),
            user.get_reclaim_category_display(),
            _never(user.days_inactive),
            user.last_sign_in.strftime("%Y-%m-%d") if user.last_sign_in else "Never",
            user.email_send_count,
            user.teams_message_count,
            _gb(user.mailbox_size_bytes),
        ]
        for user in reclaim_candidates(run)
    ]

    row = _write_table(
        ws,
        row,
        [
            "User",
            "Name",
            "Department",
            "Licences",
            "Reason",
            "Days inactive",
            "Last sign-in",
            "Emails sent",
            "Teams messages",
            "Mailbox GB",
        ],
        rows,
        widths=[34, 26, 20, 30, 26, 13, 14, 12, 15, 12],
    )

    cell = ws.cell(
        row=row,
        column=2,
        value=(
            "Verify each row with the customer before removing a licence. Removing a seat "
            "deletes the mailbox after the Microsoft retention period; confirm no legal "
            "hold or business need applies."
        ),
    )
    cell.font = MUTED_FONT


def _blocked_sheet(ws, run) -> None:
    _prepare(ws)
    row = _title_block(
        ws,
        "Dormant but excluded from reclaim",
        "Inactive seats that must not be removed, and why. Shown so the totals reconcile.",
    )

    rows = [
        [
            user.upn,
            user.display_name,
            ", ".join(user.sku_names),
            user.get_reclaim_category_display(),
            user.get_block_reason_display(),
            _never(user.days_inactive),
        ]
        for user in blocked_candidates(run)
    ]

    _write_table(
        ws,
        row,
        ["User", "Name", "Licences", "Would be", "Excluded because", "Days inactive"],
        rows,
        widths=[34, 26, 30, 24, 34, 13],
    )


def _users_sheet(ws, run) -> None:
    _prepare(ws)
    row = _title_block(
        ws, "Per-user activity", "Every licensed user across Outlook, Teams and OneDrive"
    )

    rows = [
        [
            user.upn,
            user.display_name,
            user.department,
            user.job_title,
            "Enabled" if user.account_enabled else "Disabled",
            ", ".join(user.sku_names),
            user.licence_count,
            "Group" if user.group_assigned else "Direct",
            user.last_sign_in.strftime("%Y-%m-%d") if user.last_sign_in else "Never",
            _never(user.days_inactive),
            user.email_send_count,
            user.email_receive_count,
            user.email_read_count,
            user.teams_message_count,
            user.teams_meeting_count,
            user.onedrive_file_count,
            user.last_activity_exchange.strftime("%Y-%m-%d")
            if user.last_activity_exchange
            else "",
            user.last_activity_teams.strftime("%Y-%m-%d") if user.last_activity_teams else "",
            user.get_reclaim_category_display(),
        ]
        for user in run.users.all()
    ]

    _write_table(
        ws,
        row,
        [
            "User",
            "Name",
            "Department",
            "Job title",
            "Account",
            "Licences",
            "Count",
            "Assignment",
            "Last sign-in",
            "Days inactive",
            "Sent",
            "Received",
            "Read",
            "Teams messages",
            "Teams meetings",
            "OneDrive files",
            "Last Exchange",
            "Last Teams",
            "Status",
        ],
        rows,
        widths=[
            32, 24, 18, 22, 10, 28, 8, 12, 14, 13,
            9, 10, 9, 15, 15, 14, 14, 13, 24,
        ],
    )


def _mailbox_sheet(ws, run) -> None:
    """The direct successor to the original PowerShell workbook."""
    _prepare(ws)
    row = _title_block(
        ws, "Mailbox detail", "Storage, quota, archive and hold state per mailbox"
    )

    rows = []
    for user in run.users.exclude(mailbox_size_bytes__isnull=True):
        usage_pct = user.mailbox_usage_pct
        rows.append(
            [
                user.display_name,
                user.upn,
                user.mailbox_type,
                user.department,
                _gb(user.mailbox_size_bytes),
                _gb(user.mailbox_quota_bytes) if user.mailbox_quota_bytes else "Unlimited",
                f"{usage_pct}%" if usage_pct is not None else "—",
                user.mailbox_item_count,
                user.archive_status or "None",
                _gb(user.archive_size_bytes) or 0,
                "Yes" if user.litigation_hold else "No",
                user.retention_policy or "None",
                user.last_activity_exchange.strftime("%Y-%m-%d")
                if user.last_activity_exchange
                else "Never",
            ]
        )

    row = _write_table(
        ws,
        row,
        [
            "Name",
            "Email",
            "Type",
            "Department",
            "Mailbox GB",
            "Quota GB",
            "Usage %",
            "Items",
            "Archive",
            "Archive GB",
            "Litigation hold",
            "Retention policy",
            "Last activity",
        ],
        rows,
        widths=[26, 32, 16, 18, 12, 12, 10, 12, 12, 12, 15, 24, 14],
    )

    cell = ws.cell(
        row=row,
        column=2,
        value=(
            "Last activity is the Graph reports figure, not Exchange LastLogonTime. "
            "Background mailbox processes reset LastLogonTime and make unused mailboxes "
            "appear active, so it is not used for licence decisions."
        ),
    )
    cell.font = MUTED_FONT


def _coverage_sheet(ws, data) -> None:
    """What was not collected. Never a silent gap (rule 3)."""
    _prepare(ws)
    row = _title_block(
        ws,
        "Collection coverage",
        "What could not be read, and what it means for the figures in this workbook",
    )

    notes = data["coverage_notes"]
    if not notes:
        cell = ws.cell(
            row=row,
            column=2,
            value="All usage collectors returned data. No gaps affect this workbook.",
        )
        cell.font = Font(name=BODY, size=11, color=OK_GREEN)
        return

    _write_table(
        ws,
        row,
        ["Collector", "Status", "What is missing", "Detail"],
        [
            [n["collector"], n["status"], n["impact"], n["detail"]]
            for n in notes
        ],
        widths=[30, 16, 60, 60],
        filter_on=False,
    )
