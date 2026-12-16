"""Three-tier pre-flight health check. BUILD_PLAN §13.5, §13.6.

The output is deliberately actionable rather than a boolean:

    Tier A (app-only)      OK   — 31 collectors ready
    Tier B (certificate)   FAIL — Global Reader not assigned to service principal
                                  7 Purview collectors will be skipped
    Tier C (delegated)     ---  — not authenticated, 3 Power Platform collectors pending
    Azure ARM              FAIL — Reader not found at Tenant Root Group scope
"""

from __future__ import annotations

import logging
from collections import defaultdict

from django.conf import settings
from django.utils import timezone

from apps.core.models import AuthTier

from .registry import all_collectors

logger = logging.getLogger(__name__)


def azure_reader_command(tenant_guid: str) -> str:
    """The exact command the customer runs. BUILD_PLAN §13.5.

    Deliberately not automated: doing so needs a write scope on the consent
    screen, which destroys the read-only proposition that makes consent easy.
    """
    return (
        f"az role assignment create \\\n"
        f"  --assignee {settings.CPS_APP_ID or '{CPS_APP_ID}'} \\\n"
        f'  --role "Reader" \\\n'
        f'  --scope "/providers/Microsoft.Management/managementGroups/{tenant_guid}"'
    )


def global_reader_command() -> str:
    """Global Reader rather than Compliance Administrator: read-only, covers the
    compliance surface, and reads better on a security review (§13.5).
    """
    app_id = settings.CPS_APP_ID or "{CPS_APP_ID}"
    return (
        f"$sp = Get-MgServicePrincipal -Filter \"appId eq '{app_id}'\"\n"
        f"$role = Get-MgDirectoryRole -Filter \"displayName eq 'Global Reader'\"\n"
        f"New-MgDirectoryRoleMemberByRef -DirectoryRoleId $role.Id `\n"
        f'  -BodyParameter @{{ "@odata.id" = '
        f'"https://graph.microsoft.com/v1.0/directoryObjects/$($sp.Id)" }}'
    )


def _collector_counts(tier: str) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for collector in all_collectors():
        if collector.auth_tier == tier:
            counts[collector.service] += 1
    return dict(counts)


def probe_tier(tier: str, tenant, consent) -> dict[str, dict]:
    """Probe one auth tier, returning {service: outcome}."""
    counts = _collector_counts(tier)

    if consent is None:
        return {
            service: {
                "is_reachable": False,
                "message": "No active admin consent for this tenant.",
                "remediation": "Generate a consent link and have a Global Administrator accept it.",
                "collectors_blocked": n,
            }
            for service, n in counts.items()
        } or {"graph": {"is_reachable": False, "message": "No active admin consent."}}

    if tier == AuthTier.A:
        return _probe_tier_a(tenant, counts)
    if tier == AuthTier.B:
        return _probe_tier_b(tenant, counts)
    return _probe_tier_c(tenant, counts)


def _probe_tier_a(tenant, counts) -> dict[str, dict]:
    from .auth import ARM_SCOPE, graph_client, tier_a_credential

    outcomes: dict[str, dict] = {}

    # -- Graph -------------------------------------------------------------
    try:
        graph_client(tenant.tenant_id)
        outcomes["graph"] = {
            "is_reachable": True,
            "message": "Client credentials accepted.",
            "collectors_ready": counts.get("graph", 0),
        }
    except Exception as exc:
        outcomes["graph"] = {
            "is_reachable": False,
            "message": f"{exc.__class__.__name__}: {exc}",
            "remediation": "Confirm admin consent was granted for the CPS application.",
            "collectors_blocked": counts.get("graph", 0),
        }

    # -- Azure ARM ---------------------------------------------------------
    # Consent alone is never enough here. Reader must be present at Tenant Root
    # Group scope; subscription-level Reader yields no landing zone assessment
    # at all, not a degraded one (§16).
    blocked = counts.get("azure_arm", 0)
    try:
        credential = tier_a_credential(tenant.tenant_id)
        credential.get_token(ARM_SCOPE)
        has_root = _has_root_management_group_reader(credential, tenant.tenant_id)
        outcomes["azure_arm"] = {
            "is_reachable": has_root,
            "message": (
                "Reader confirmed at Tenant Root Group scope."
                if has_root
                else "Token issued, but Reader was not found at Tenant Root Group scope. "
                "Management groups are invisible — no landing zone assessment is possible."
            ),
            "missing_roles": [] if has_root else ["Reader @ Tenant Root Group"],
            "remediation": "" if has_root else azure_reader_command(tenant.tenant_id),
            "collectors_ready": blocked if has_root else 0,
            "collectors_blocked": 0 if has_root else blocked,
        }
    except Exception as exc:
        outcomes["azure_arm"] = {
            "is_reachable": False,
            "message": f"{exc.__class__.__name__}: {exc}",
            "missing_roles": ["Reader @ Tenant Root Group"],
            "remediation": azure_reader_command(tenant.tenant_id),
            "collectors_blocked": blocked,
        }
    return outcomes


def _has_root_management_group_reader(credential, tenant_guid: str) -> bool:
    """Root Management Group Id equals the Tenant Id (§5.4 of the runbook)."""
    try:
        from azure.mgmt.managementgroups import ManagementGroupsAPI

        client = ManagementGroupsAPI(credential)
        client.management_groups.get(group_id=tenant_guid)
        return True
    except Exception as exc:
        logger.info("Root MG probe failed for %s: %s", tenant_guid, exc.__class__.__name__)
        return False


def service_principal_has_role(tenant, role_name: str = "Global Reader") -> tuple[bool | None, str]:
    """Whether the CPS service principal holds a directory role.

    Queried from the PRINCIPAL, not from the role. Enumerating
    ``/directoryRoles/{id}/members`` requires Directory.Read.All or
    RoleManagement.Read.Directory, and without them Graph returns an EMPTY LIST
    rather than a permission error — indistinguishable from "no members", so an
    assignment that exists reads as missing. ``/servicePrincipals/{id}/memberOf``
    answers correctly under Application.Read.All.

    Returns ``(True | False | None, message)``. ``None`` means undetermined —
    the probe itself failed — which must not be reported as "not assigned".
    """
    # GraphRestClient, not graph_client(): the latter returns the msgraph SDK's
    # GraphServiceClient, which has no .get(). The collectors all use this thin
    # REST wrapper and so should this.
    from .auth import tier_a_credential
    from .graph_client import GraphRestClient

    try:
        client = GraphRestClient(tier_a_credential(tenant.tenant_id))
        found = client.get(
            "/servicePrincipals", params={"$filter": f"appId eq '{settings.CPS_APP_ID}'"}
        )
        principals = found.get("value") or []
        if not principals:
            return False, (
                "The CPS application has no service principal in this tenant, which "
                "means admin consent has not been granted yet. Consent creates it."
            )

        object_id = principals[0].get("id")
        member_of = client.get(f"/servicePrincipals/{object_id}/memberOf")
        roles = [
            entry.get("displayName")
            for entry in (member_of.get("value") or [])
            if "directoryRole" in str(entry.get("@odata.type", ""))
        ]
        if role_name in roles:
            return True, f"{role_name} is assigned to the CPS service principal."
        return False, (
            f"{role_name} is not assigned. Directory roles held: "
            f"{', '.join(roles) if roles else 'none'}."
        )
    except Exception as exc:
        return None, f"Could not determine role assignment: {exc.__class__.__name__}: {exc}"


def _probe_tier_b(tenant, counts) -> dict[str, dict]:
    """Two independent prerequisites, reported separately.

    A certificate that cannot be retrieved and a directory role that was never
    assigned are different problems with different fixes. Collapsing them into
    one row meant the health check offered the Global Reader command for a
    failure that was actually about the certificate — telling a customer to
    re-run something they had already done correctly.
    """
    from .auth import tier_b_credential

    blocked = sum(counts.values())
    outcomes: dict[str, dict] = {}

    # -- 1. Certificate availability --------------------------------------
    try:
        with tier_b_credential() as credential:
            source = {
                "thumbprint": "local certificate store (development only)",
                "pfx": "file or Key Vault",
            }.get(credential.kind, credential.kind)
        outcomes["exchange_certificate"] = {
            "is_reachable": True,
            "message": f"Tier B certificate resolved from the {source}.",
            "collectors_ready": blocked,
        }
    except Exception as exc:
        outcomes["exchange_certificate"] = {
            "is_reachable": False,
            "message": str(exc),
            # Deliberately not the Global Reader command: this failure is about
            # the certificate, and offering the role command sends the customer
            # to re-do something unrelated.
            "remediation": (
                "Set AZURE_KEY_VAULT_URL and upload the certificate for production, "
                "or EXO_CERT_THUMBPRINT / EXO_CERT_PATH for local development."
            ),
            "collectors_blocked": blocked,
        }

    # -- 2. Directory role on the service principal ------------------------
    has_role, message = service_principal_has_role(tenant, "Global Reader")

    if has_role is None:
        # Undetermined is neither pass nor fail. Claiming "Missing: Global
        # Reader" here would repeat the exact error this check exists to
        # prevent — telling a customer to reassign a role that may already be
        # correct, because the probe could not see it.
        outcomes["exchange_directory_role"] = {
            "is_reachable": False,
            "message": f"{message} The role has NOT been shown to be missing.",
            "missing_roles": [],
            "remediation": "",
            "collectors_blocked": 0,
        }
    else:
        outcomes["exchange_directory_role"] = {
            "is_reachable": has_role,
            "message": message,
            "missing_roles": [] if has_role else ["Global Reader"],
            "remediation": "" if has_role else global_reader_command(),
            "collectors_ready": blocked if has_role else 0,
            "collectors_blocked": 0 if has_role else blocked,
        }
    return outcomes


def _probe_tier_c(tenant, counts) -> dict[str, dict]:
    """Tier C is attended by nature — it cannot be probed unattended."""
    pending = sum(counts.values())

    # No Tier C collectors are registered, so there is nothing to authenticate
    # for. Reporting FAIL against zero collectors is noise that makes a healthy
    # tenant look broken.
    if pending == 0:
        return {
            "power_platform": {
                "is_reachable": True,
                "message": (
                    "Not applicable — no delegated collectors are registered, so "
                    "no attended sign-in is required."
                ),
                "collectors_ready": 0,
                "collectors_blocked": 0,
            }
        }

    is_live = tenant.delegated_sessions.filter(expires_at__gt=timezone.now()).exists()
    return {
        "power_platform": {
            "is_reachable": is_live,
            "message": (
                "Delegated session active."
                if is_live
                else f"Not authenticated. {pending} collectors pending an attended sign-in."
            ),
            "remediation": (
                ""
                if is_live
                else "Click 'Authenticate Power Platform' during the session and read the "
                "device code to the customer administrator."
            ),
            "collectors_ready": pending if is_live else 0,
            "collectors_blocked": 0 if is_live else pending,
        }
    }
