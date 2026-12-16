"""Microsoft Defender and SharePoint collectors — Zero Trust SecOps and Data.

These answer "assume breach": whether posture is measured, whether incidents
are being worked, and whether identity threat detection is actually running.
"""

from datetime import UTC, datetime, timedelta

from apps.collectors.base import UnauthorisedError
from apps.collectors.registry import register_collector

from .base import GraphCollector


def _parse(dt: str | None):
    if not dt:
        return None
    try:
        return datetime.fromisoformat(dt.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


@register_collector
class SecureScoreCollector(GraphCollector):
    key = "defender.secure_score"
    display_name = "Microsoft Secure Score"
    endpoint = "/security/secureScores"
    required_scopes = ["SecurityEvents.Read.All"]
    answers = ["SEC-001"]
    is_optional = True

    def collect(self, client, tenant):
        latest = next(
            iter(client.list("/security/secureScores", params={"$top": "1"}, max_pages=1)), None
        )
        if latest is None:
            return {"available": False, "score_pct": 0.0}

        current = latest.get("currentScore") or 0
        maximum = latest.get("maxScore") or 0
        comparisons = {
            c.get("basis"): c.get("averageScore")
            for c in latest.get("averageComparativeScores") or []
        }
        controls = latest.get("controlScores") or []
        return {
            "available": True,
            "current_score": current,
            "max_score": maximum,
            "score_pct": round(current / maximum * 100, 1) if maximum else 0.0,
            # Microsoft's comparison against tenants of similar seat count — a
            # benchmark that does not depend on CPS's own n>=5 rule.
            "similar_size_average": comparisons.get("TotalSeats"),
            "all_tenants_average": comparisons.get("AllTenants"),
            "scored_at": latest.get("createdDateTime"),
            "control_count": len(controls),
            "zero_score_controls": sum(1 for c in controls if not c.get("score")),
        }


@register_collector
class IncidentsCollector(GraphCollector):
    """Whether the security team is keeping up with what Defender raises."""

    key = "defender.incidents"
    display_name = "Defender XDR incidents"
    endpoint = "/security/incidents"
    required_scopes = ["SecurityIncident.Read.All"]
    answers = ["SEC-002"]
    is_optional = True

    STALE_DAYS = 7

    def collect(self, client, tenant):
        cutoff = datetime.now(UTC) - timedelta(days=self.STALE_DAYS)
        incidents = []
        for status in ("active", "inProgress"):
            incidents += list(
                client.list(
                    "/security/incidents",
                    params={"$filter": f"status eq '{status}'", "$top": "50"},
                    max_pages=20,
                )
            )

        serious = [i for i in incidents if i.get("severity") in ("high", "medium")]
        high = [i for i in incidents if i.get("severity") == "high"]
        stale_serious = [
            i for i in serious if (_parse(i.get("createdDateTime")) or cutoff) < cutoff
        ]
        return {
            "open_count": len(incidents),
            "open_high_count": len(high),
            "open_serious_count": len(serious),
            "serious_older_than_7_days": len(stale_serious),
            "unassigned_high_count": sum(1 for i in high if not i.get("assignedTo")),
            "oldest_serious": sorted(
                (
                    {
                        "name": i.get("displayName"),
                        "severity": i.get("severity"),
                        "created": i.get("createdDateTime"),
                    }
                    for i in stale_serious
                ),
                key=lambda i: i["created"] or "",
            )[:20],
        }


@register_collector
class IdentityHealthCollector(GraphCollector):
    """Defender for Identity: are the sensors there, and are they healthy?"""

    key = "defender.identity_health"
    display_name = "Defender for Identity sensor health"
    endpoint = "/security/identities/healthIssues"
    required_scopes = ["SecurityIdentitiesHealth.Read.All"]
    answers = ["SEC-003"]
    is_optional = True

    def collect(self, client, tenant):
        try:
            issues = list(
                client.list(
                    "/security/identities/healthIssues",
                    params={"$filter": "status eq 'open'"},
                    max_pages=10,
                )
            )
        except UnauthorisedError as exc:
            # Graph answers 403 "Tenant is not onboarded to Microsoft Defender
            # for Identity" — a fact about the tenant, not about CPS's access.
            # Reported as no sensors, which the framework sends to review.
            if "not onboarded" not in str(exc).lower():
                raise
            return {
                "onboarded": False,
                "open_issue_count": 0,
                "open_high_count": 0,
                "open_issues": [],
                "sensors_readable": True,
                "sensor_count": 0,
                "unhealthy_sensor_count": 0,
            }
        try:
            sensors = list(client.list("/security/identities/sensors", beta=True))
            sensors_readable = True
        except UnauthorisedError:
            raise
        except Exception:
            # Sensor inventory is beta-only. Without it the health issues still
            # stand; only "are there any sensors at all" becomes a question.
            sensors, sensors_readable = [], False

        high = [i for i in issues if i.get("severity") == "high"]
        return {
            "onboarded": True,
            "open_issue_count": len(issues),
            "open_high_count": len(high),
            "open_issues": [
                {"title": i.get("displayName"), "severity": i.get("severity")} for i in issues[:30]
            ],
            "sensors_readable": sensors_readable,
            "sensor_count": len(sensors),
            "unhealthy_sensor_count": sum(
                1 for s in sensors if str(s.get("healthStatus", "")).lower() not in ("healthy", "")
            ),
        }


@register_collector
class SharePointSettingsCollector(GraphCollector):
    """External sharing posture — the oversharing surface Copilot inherits."""

    key = "graph.sharepoint_settings"
    display_name = "SharePoint and OneDrive sharing settings"
    endpoint = "/admin/sharepoint/settings"
    required_scopes = ["SharePointTenantSettings.Read.All"]
    answers = ["DATA-031", "AI-004"]
    is_optional = True

    def collect(self, client, tenant):
        settings = client.get("/admin/sharepoint/settings")
        capability = settings.get("sharingCapability") or "unknown"
        return {
            # externalUserAndGuestSharing is the only level that permits
            # "Anyone" links — unauthenticated, forwardable access.
            "sharing_capability": capability,
            "anyone_links_allowed": capability == "externalUserAndGuestSharing",
            "external_sharing_enabled": capability not in ("disabled", "unknown"),
            "external_resharing_allowed": bool(settings.get("isResharingByExternalUsersEnabled")),
            "domain_restriction_mode": settings.get("sharingDomainRestrictionMode") or "none",
            "unmanaged_sync_restricted": bool(
                settings.get("isUnmanagedSyncAppForTenantRestricted")
            ),
            "idle_sign_out_enabled": bool(
                (settings.get("idleSessionSignOut") or {}).get("isEnabled")
            ),
        }
