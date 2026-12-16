"""Resolve a tenant ID from a domain name.

Entra publishes an unauthenticated OIDC discovery document per domain, and its
``issuer`` carries the directory GUID. So the consultant never has to ask the
customer for a GUID or type one — the domain is enough, and the platform
resolves the rest.

This keeps the wrong-tenant protection in §13.4 while removing the manual step
that made it feel like bureaucracy. Where a GUID *is* supplied, discovery
becomes an independent second opinion: if the two disagree, one of them is
wrong and the run must not proceed on a guess.
"""

from __future__ import annotations

import logging
import re

import requests

logger = logging.getLogger(__name__)

DISCOVERY_URL = "https://login.microsoftonline.com/{domain}/v2.0/.well-known/openid-configuration"

_GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


class TenantNotFound(Exception):
    """The domain does not resolve to a Microsoft Entra tenant."""


class DiscoveryUnavailable(Exception):
    """Microsoft could not be reached. Distinct from 'no such tenant'."""


def discover_tenant_id(domain: str, *, timeout: int = 10) -> str:
    """Return the directory (tenant) GUID for ``domain``.

    Raises ``TenantNotFound`` when the domain is not an Entra tenant, and
    ``DiscoveryUnavailable`` when the lookup itself failed — the caller must
    treat those differently, because a network blip is not evidence that the
    customer has no tenant.
    """
    domain = (domain or "").strip().lower().removeprefix("@")
    if not domain:
        raise TenantNotFound("No domain supplied.")

    try:
        response = requests.get(DISCOVERY_URL.format(domain=domain), timeout=timeout)
    except requests.RequestException as exc:
        logger.info("Tenant discovery for %s failed: %s", domain, exc.__class__.__name__)
        raise DiscoveryUnavailable("Could not reach Microsoft to look up the tenant.") from exc

    if response.status_code == 400:
        raise TenantNotFound(
            f"{domain} does not resolve to a Microsoft Entra tenant. Check the "
            f"spelling, or use the domain their email addresses actually use."
        )
    if response.status_code != 200:
        raise DiscoveryUnavailable(
            f"Microsoft returned {response.status_code} looking up {domain}."
        )

    issuer = (response.json() or {}).get("issuer", "")
    match = _GUID.search(issuer)
    if not match:
        raise TenantNotFound(f"No tenant identifier in the discovery document for {domain}.")
    return match.group().lower()


def validate_tenant_id(tenant_id: str, *, timeout: int = 10) -> str:
    """Confirm a directory GUID belongs to a real Entra tenant.

    The same discovery document answers for a GUID as for a domain, so a tenant
    ID can be checked without the customer having a custom domain — and a
    plausible-looking but wrong GUID is rejected rather than accepted and
    discovered three weeks later.
    """
    tenant_id = (tenant_id or "").strip().lower()
    if not _GUID.fullmatch(tenant_id):
        raise TenantNotFound("Not a valid directory ID. Expected a GUID.")
    # Discovery echoes the tenant back in the issuer, so this both validates
    # existence and normalises the value.
    return discover_tenant_id(tenant_id, timeout=timeout)


def verify_domain_matches_tenant(domain: str, tenant_id: str) -> tuple[bool, str]:
    """Cross-check a supplied GUID against the domain.

    Returns ``(is_consistent, message)``. A discovery failure is reported as
    consistent — an unreachable endpoint must not block recording a tenant the
    consultant has confirmed by other means.
    """
    try:
        discovered = discover_tenant_id(domain)
    except DiscoveryUnavailable as exc:
        return True, f"Could not verify: {exc}"
    except TenantNotFound as exc:
        return False, str(exc)

    if discovered == (tenant_id or "").strip().lower():
        return True, f"Verified against {domain}."
    return False, (
        f"{domain} belongs to tenant {discovered}, not {tenant_id}. One of the two is "
        f"wrong — recording the wrong tenant produces a complete report against the "
        f"wrong environment, with no error to warn you."
    )
