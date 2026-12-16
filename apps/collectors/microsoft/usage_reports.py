"""Microsoft 365 usage reports — per-user activity across the workloads.

These answer a different question from the rest of the suite. A security
collector asks "is this configured safely"; these ask "is this being used, and
is it worth what the customer pays for it". They carry no `answers` codes: none
of them feed a canonical control, and a licence-utilisation figure must never
find its way into a compliance score (see apps/usage/models.py for why).

Two things about this API that are easy to get wrong:

1. It returns CSV behind a 302, not JSON. See GraphRestClient.report_csv().

2. Usernames may be pseudonymised. Entra has a tenant-level setting that
   replaces every UPN in every usage report with an opaque token. It is
   commonly on, it fails silently, and it makes per-individual reporting
   impossible. ReportPseudonymisationCollector detects it so the pre-flight
   check catches it rather than the consultant discovering it in the output.

Period is D30 throughout. D7 is too short to distinguish a quiet fortnight from
an unused licence; D90 is slow and spans most notice periods.
"""

from __future__ import annotations

from apps.collectors.registry import register_collector

from .base import GraphCollector

#: The reporting window for every collector here. Changing this changes what
#: "inactive" means, so it is deliberately one constant rather than per-class.
PERIOD = "D30"


def _int(row: dict, *names: str) -> int:
    """Read the first present column as an int, tolerating blanks.

    Report columns are blank rather than zero for a user who did nothing, and
    Microsoft renames them between API versions ("Send Count" became
    "Sent Count"), so callers pass every spelling they have seen.
    """
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            try:
                return int(float(value))
            except (TypeError, ValueError):
                continue
    return 0


def _text(row: dict, *names: str) -> str:
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            return str(value)
    return ""


def _flag(row: dict, *names: str) -> bool:
    return _text(row, *names).strip().lower() in {"true", "yes", "1"}


@register_collector
class ReportPseudonymisationCollector(GraphCollector):
    """Whether usage reports name users or hide them behind opaque tokens.

    Must run before anything else here is trusted. When this is on, every
    per-user collector below still succeeds and still returns rows — the rows
    just cannot be attributed to a person, which silently destroys the
    per-individual reporting this whole app exists to produce.
    """

    key = "usage.pseudonymisation"
    display_name = "Usage report identity setting"
    endpoint = "/admin/reportSettings"
    required_scopes = ["ReportSettings.Read.All"]

    def collect(self, client, tenant):
        settings = client.get("/admin/reportSettings")
        concealed = bool(settings.get("displayConcealedNames"))
        return {
            "names_concealed": concealed,
            "per_user_reporting_possible": not concealed,
            "remediation": (
                "Microsoft 365 admin centre → Settings → Org settings → Reports → "
                "clear 'Display concealed user, group, and site names in all reports'. "
                "Requires a Global Administrator, and reports repopulate with real "
                "names immediately."
            )
            if concealed
            else "",
        }


@register_collector
class Office365ActiveUsersCollector(GraphCollector):
    """Per-user last-activity date for every workload at once.

    The spine of the licence position: one row per licensed user, with the last
    date they touched Exchange, SharePoint, OneDrive, Teams and the rest. This
    is the authoritative inactivity signal — mailbox LastLogonTime is not,
    because background processes touch mailboxes and reset it.
    """

    key = "usage.office365_active_users"
    display_name = "Per-user activity across M365 workloads"
    endpoint = "/reports/getOffice365ActiveUserDetail"
    required_scopes = ["Reports.Read.All"]

    def collect(self, client, tenant):
        rows = client.report_csv(f"/reports/getOffice365ActiveUserDetail(period='{PERIOD}')")

        users = []
        for row in rows:
            users.append(
                {
                    "upn": _text(row, "User Principal Name"),
                    "display_name": _text(row, "Display Name"),
                    "deleted": _flag(row, "Is Deleted"),
                    "has_licence": _flag(row, "Has Exchange License")
                    or _flag(row, "Has SharePoint License")
                    or _flag(row, "Has OneDrive License")
                    or _flag(row, "Has Teams License"),
                    "assigned_products": [
                        p.strip() for p in _text(row, "Assigned Products").split("+") if p.strip()
                    ],
                    "last_activity": {
                        "exchange": _text(row, "Exchange Last Activity Date"),
                        "sharepoint": _text(row, "SharePoint Last Activity Date"),
                        "onedrive": _text(row, "OneDrive Last Activity Date"),
                        "teams": _text(row, "Teams Last Activity Date"),
                        "yammer": _text(row, "Yammer Last Activity Date"),
                        "skype": _text(row, "Skype For Business Last Activity Date"),
                    },
                }
            )

        licensed = [u for u in users if u["has_licence"] and not u["deleted"]]
        never_active = [u for u in licensed if not any(u["last_activity"].values())]
        return {
            "period": PERIOD,
            "row_count": len(rows),
            "licensed_count": len(licensed),
            # A licensed user with no activity anywhere in the window is the
            # single most actionable row in a renewal conversation.
            "no_activity_count": len(never_active),
            "users": users,
        }


@register_collector
class EmailActivityCollector(GraphCollector):
    """Per-user Outlook send/read/receive volumes."""

    key = "usage.email_activity"
    display_name = "Per-user Outlook activity"
    endpoint = "/reports/getEmailActivityUserDetail"
    required_scopes = ["Reports.Read.All"]

    def collect(self, client, tenant):
        rows = client.report_csv(f"/reports/getEmailActivityUserDetail(period='{PERIOD}')")

        users = []
        for row in rows:
            send = _int(row, "Send Count", "Sent Count")
            receive = _int(row, "Receive Count", "Received Count")
            read = _int(row, "Read Count")
            users.append(
                {
                    "upn": _text(row, "User Principal Name"),
                    "display_name": _text(row, "Display Name"),
                    "deleted": _flag(row, "Is Deleted"),
                    "last_activity": _text(row, "Last Activity Date"),
                    "send_count": send,
                    "receive_count": receive,
                    "read_count": read,
                    "meeting_created": _int(row, "Meeting Created Count"),
                    "meeting_interacted": _int(row, "Meeting Interacted Count"),
                    "total_activity": send + receive + read,
                }
            )

        active = [u for u in users if u["total_activity"] > 0 and not u["deleted"]]
        return {
            "period": PERIOD,
            "row_count": len(rows),
            "active_count": len(active),
            "silent_count": sum(1 for u in users if not u["deleted"] and u["send_count"] == 0),
            "total_sent": sum(u["send_count"] for u in users),
            "total_received": sum(u["receive_count"] for u in users),
            "users": users,
        }


@register_collector
class MailboxUsageCollector(GraphCollector):
    """Per-mailbox storage and quota, from Graph rather than the sidecar.

    Deliberately overlaps apps/collectors/powershell/mailbox.py. Graph is
    cheaper and always available; the sidecar returns fields Graph does not
    expose at all (litigation hold, retention policy, account enabled). The
    usage app reconciles them and records which source each field came from.
    """

    key = "usage.mailbox_storage"
    display_name = "Per-mailbox storage and quota"
    endpoint = "/reports/getMailboxUsageDetail"
    required_scopes = ["Reports.Read.All"]

    def collect(self, client, tenant):
        rows = client.report_csv(f"/reports/getMailboxUsageDetail(period='{PERIOD}')")

        mailboxes = []
        for row in rows:
            used = _int(row, "Storage Used (Byte)")
            quota = _int(row, "Prohibit Send/Receive Quota (Byte)")
            mailboxes.append(
                {
                    "upn": _text(row, "User Principal Name"),
                    "display_name": _text(row, "Display Name"),
                    "deleted": _flag(row, "Is Deleted"),
                    "last_activity": _text(row, "Last Activity Date"),
                    "item_count": _int(row, "Item Count"),
                    "storage_used_bytes": used,
                    "issue_warning_quota_bytes": _int(row, "Issue Warning Quota (Byte)"),
                    "prohibit_send_quota_bytes": _int(row, "Prohibit Send Quota (Byte)"),
                    "prohibit_send_receive_quota_bytes": quota,
                    "deleted_item_count": _int(row, "Deleted Item Count"),
                    "deleted_item_size_bytes": _int(row, "Deleted Item Size (Byte)"),
                    "has_archive": _flag(row, "Has Archive"),
                    "usage_pct": round(used / quota * 100, 1) if quota else None,
                }
            )

        total = sum(m["storage_used_bytes"] for m in mailboxes)
        return {
            "period": PERIOD,
            "mailbox_count": len(mailboxes),
            "total_storage_bytes": total,
            "total_storage_gb": round(total / 1024**3, 2),
            "near_quota_count": sum(
                1 for m in mailboxes if m["usage_pct"] is not None and m["usage_pct"] >= 90
            ),
            "archive_enabled_count": sum(1 for m in mailboxes if m["has_archive"]),
            "mailboxes": mailboxes,
        }


@register_collector
class TeamsActivityCollector(GraphCollector):
    key = "usage.teams_activity"
    display_name = "Per-user Teams activity"
    endpoint = "/reports/getTeamsUserActivityUserDetail"
    required_scopes = ["Reports.Read.All"]

    def collect(self, client, tenant):
        rows = client.report_csv(f"/reports/getTeamsUserActivityUserDetail(period='{PERIOD}')")

        users = []
        for row in rows:
            chat = _int(row, "Team Chat Message Count")
            private = _int(row, "Private Chat Message Count")
            calls = _int(row, "Call Count")
            meetings = _int(row, "Meeting Count")
            users.append(
                {
                    "upn": _text(row, "User Principal Name"),
                    "deleted": _flag(row, "Is Deleted"),
                    "last_activity": _text(row, "Last Activity Date"),
                    "team_chat_count": chat,
                    "private_chat_count": private,
                    "call_count": calls,
                    "meeting_count": meetings,
                    "meetings_organised": _int(row, "Meetings Organized Count"),
                    "meetings_attended": _int(row, "Meetings Attended Count"),
                    "audio_duration": _text(row, "Audio Duration"),
                    "video_duration": _text(row, "Video Duration"),
                    "assigned_products": [
                        p.strip() for p in _text(row, "Assigned Products").split("+") if p.strip()
                    ],
                    "total_activity": chat + private + calls + meetings,
                }
            )

        return {
            "period": PERIOD,
            "row_count": len(rows),
            "active_count": sum(1 for u in users if u["total_activity"] > 0 and not u["deleted"]),
            "total_meetings": sum(u["meeting_count"] for u in users),
            "total_calls": sum(u["call_count"] for u in users),
            "users": users,
        }


@register_collector
class OneDriveUsageCollector(GraphCollector):
    key = "usage.onedrive"
    display_name = "Per-user OneDrive storage and activity"
    endpoint = "/reports/getOneDriveUsageAccountDetail"
    required_scopes = ["Reports.Read.All"]

    def collect(self, client, tenant):
        rows = client.report_csv(f"/reports/getOneDriveUsageAccountDetail(period='{PERIOD}')")

        accounts = []
        for row in rows:
            used = _int(row, "Storage Used (Byte)")
            allocated = _int(row, "Storage Allocated (Byte)")
            accounts.append(
                {
                    "upn": _text(row, "Owner Principal Name"),
                    "display_name": _text(row, "Owner Display Name"),
                    "deleted": _flag(row, "Is Deleted"),
                    "last_activity": _text(row, "Last Activity Date"),
                    "file_count": _int(row, "File Count"),
                    "active_file_count": _int(row, "Active File Count"),
                    "storage_used_bytes": used,
                    "storage_allocated_bytes": allocated,
                    "usage_pct": round(used / allocated * 100, 1) if allocated else None,
                }
            )

        total = sum(a["storage_used_bytes"] for a in accounts)
        return {
            "period": PERIOD,
            "account_count": len(accounts),
            "total_storage_bytes": total,
            "total_storage_gb": round(total / 1024**3, 2),
            # An empty OneDrive on a paid licence is a strong reclaim signal.
            "empty_count": sum(1 for a in accounts if a["file_count"] == 0),
            "accounts": accounts,
        }


@register_collector
class SharePointUsageCollector(GraphCollector):
    """Site-level, not per-user — SharePoint is not licensed per site."""

    key = "usage.sharepoint_sites"
    display_name = "SharePoint site storage and activity"
    endpoint = "/reports/getSharePointSiteUsageDetail"
    required_scopes = ["Reports.Read.All", "Sites.Read.All"]
    is_optional = True

    def collect(self, client, tenant):
        rows = client.report_csv(f"/reports/getSharePointSiteUsageDetail(period='{PERIOD}')")

        sites = []
        for row in rows:
            used = _int(row, "Storage Used (Byte)")
            sites.append(
                {
                    "site_url": _text(row, "Site URL"),
                    "owner": _text(row, "Owner Principal Name", "Owner Display Name"),
                    "deleted": _flag(row, "Is Deleted"),
                    "last_activity": _text(row, "Last Activity Date"),
                    "file_count": _int(row, "File Count"),
                    "active_file_count": _int(row, "Active File Count"),
                    "page_view_count": _int(row, "Page View Count"),
                    "visited_page_count": _int(row, "Visited Page Count"),
                    "storage_used_bytes": used,
                    "storage_allocated_bytes": _int(row, "Storage Allocated (Byte)"),
                }
            )

        total = sum(s["storage_used_bytes"] for s in sites)
        return {
            "period": PERIOD,
            "site_count": len(sites),
            "total_storage_bytes": total,
            "total_storage_gb": round(total / 1024**3, 2),
            "dormant_count": sum(1 for s in sites if s["page_view_count"] == 0),
            "sites": sites,
        }
