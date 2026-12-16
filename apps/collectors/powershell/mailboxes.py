"""Exchange mailbox collectors via the Tier B sidecar.

The fields here are the ones Graph's getMailboxUsageDetail does not expose:
litigation hold, retention policy, forwarding, archive quota, account state.
Storage and quota overlap with Graph deliberately — apps/usage reconciles them
and records which source each figure came from, because a disagreement between
the two is itself worth seeing.

Optional throughout. Tier B needs the certificate and Exchange.ManageAsApp; a
tenant where that has not been arranged must still get the Graph half of the
report rather than nothing.
"""

from apps.collectors.registry import register_collector

from .runner import PowerShellCollector

SCRIPT = "collect_mailboxes.ps1"

GB = 1024**3


class MailboxSidecarCollector(PowerShellCollector):
    """Shared base — the script runs once and every collector reads its output."""

    service = "exchange_mailboxes"
    script = SCRIPT
    is_optional = True


@register_collector
class MailboxInventoryCollector(MailboxSidecarCollector):
    key = "mailbox.inventory"
    display_name = "Mailbox inventory, storage and holds"
    payload_key = "mailboxes"
    endpoint = "Get-Mailbox / Get-MailboxStatistics"

    def shape(self, document):
        mailboxes = document.get("mailboxes") or []

        for box in mailboxes:
            used = box.get("storage_used_bytes")
            quota = box.get("prohibit_send_receive_quota_bytes")
            # None quota means unlimited, which is not the same as zero. A
            # percentage against an unlimited quota is meaningless, so it stays
            # absent rather than becoming a misleading 0 or 100.
            box["usage_pct"] = round(used / quota * 100, 1) if used is not None and quota else None
            box["storage_used_gb"] = round(used / GB, 2) if used else 0
            box["archive_size_gb"] = (
                round(box["archive_size_bytes"] / GB, 2) if box.get("archive_size_bytes") else 0
            )

        by_type: dict[str, int] = {}
        for box in mailboxes:
            key = box.get("mailbox_type") or "unknown"
            by_type[key] = by_type.get(key, 0) + 1

        total_primary = sum(b.get("storage_used_bytes") or 0 for b in mailboxes)
        total_archive = sum(b.get("archive_size_bytes") or 0 for b in mailboxes)

        return {
            "count": len(mailboxes),
            "by_type": by_type,
            "total_primary_bytes": total_primary,
            "total_archive_bytes": total_archive,
            "total_primary_gb": round(total_primary / GB, 2),
            "total_archive_gb": round(total_archive / GB, 2),
            "combined_gb": round((total_primary + total_archive) / GB, 2),
            "near_quota_count": sum(
                1 for b in mailboxes if b.get("usage_pct") is not None and b["usage_pct"] >= 90
            ),
            "unlimited_quota_count": sum(
                1 for b in mailboxes if not b.get("prohibit_send_receive_quota_bytes")
            ),
            "archive_enabled_count": sum(
                1 for b in mailboxes if str(b.get("archive_status", "")).lower() == "active"
            ),
            "disabled_account_count": sum(1 for b in mailboxes if b.get("account_disabled")),
            "shared_count": by_type.get("SharedMailbox", 0),
            "mailboxes": mailboxes,
        }


@register_collector
class MailboxHoldsCollector(MailboxSidecarCollector):
    """Holds and retention — the fields that make a mailbox unsafe to delete.

    Separate from the inventory because it answers a different question at
    renewal time: a mailbox under litigation hold cannot be reclaimed however
    inactive it looks, and offering it as a saving is a compliance incident
    rather than a cost saving.
    """

    key = "mailbox.holds"
    display_name = "Litigation holds and retention policies"
    payload_key = "mailboxes"
    endpoint = "Get-Mailbox"

    def shape(self, document):
        mailboxes = document.get("mailboxes") or []

        on_hold = [
            b for b in mailboxes if b.get("litigation_hold") or (b.get("in_place_holds") or [])
        ]
        policies: dict[str, int] = {}
        for box in mailboxes:
            name = box.get("retention_policy") or "(none)"
            policies[name] = policies.get(name, 0) + 1

        return {
            "mailbox_count": len(mailboxes),
            "litigation_hold_count": sum(1 for b in mailboxes if b.get("litigation_hold")),
            "in_place_hold_count": sum(1 for b in mailboxes if (b.get("in_place_holds") or [])),
            "any_hold_count": len(on_hold),
            "no_retention_policy_count": policies.get("(none)", 0),
            "retention_policy_distribution": policies,
            # Reclaim must exclude these outright, whatever the usage says.
            "protected_upns": sorted(b.get("upn") for b in on_hold if b.get("upn")),
        }


@register_collector
class MailboxForwardingCollector(MailboxSidecarCollector):
    key = "mailbox.forwarding"
    display_name = "Mailbox forwarding and transport rules"
    payload_key = "transport_rules"
    endpoint = "Get-Mailbox / Get-TransportRule"

    def shape(self, document):
        mailboxes = document.get("mailboxes") or []
        rules = document.get("transport_rules") or []

        forwarding = [
            {
                "upn": b.get("upn"),
                "display_name": b.get("display_name"),
                "forwarding_address": b.get("forwarding_address"),
                "forwarding_smtp_address": b.get("forwarding_smtp_address"),
                "keeps_copy": b.get("deliver_to_mailbox_and_forward"),
            }
            for b in mailboxes
            if b.get("forwarding_address") or b.get("forwarding_smtp_address")
        ]

        return {
            "forwarding_count": len(forwarding),
            "external_forwarding_count": sum(
                1 for f in forwarding if f.get("forwarding_smtp_address")
            ),
            "forwarding": forwarding,
            "transport_rule_count": len(rules),
            "enabled_transport_rule_count": sum(
                1 for r in rules if str(r.get("State", "")).lower() == "enabled"
            ),
            "transport_rules": rules,
        }


@register_collector
class MailboxCoverageCollector(MailboxSidecarCollector):
    """What the sidecar could not read. Recorded as evidence in its own right.

    §13.6: a report that simply omits an area reads as though it were assessed
    and found clean. The gap has to be visible instead.
    """

    key = "mailbox.coverage"
    display_name = "Mailbox collection coverage"
    payload_key = "unavailable"
    endpoint = "n/a"

    def shape(self, document):
        unavailable = document.get("unavailable") or []
        errors = document.get("errors") or []
        return {
            "unavailable_count": len(unavailable),
            "unavailable": unavailable,
            "error_count": len(errors),
            "errors": errors,
            "areas_requiring_manual_capture": [item.get("area") for item in unavailable],
        }
