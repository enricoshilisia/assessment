"""Raw ARM REST for resource types the installed SDKs do not cover.

Sentinel, Defender for Cloud pricing, Front Door WAF and diagnostic settings
each have an SDK, but adding four packages to read a handful of properties is
poor value. ARM's REST surface is stable and versioned, so these collectors
call it directly — and tests fake exactly one function rather than four SDKs.
"""

from __future__ import annotations

import logging

import requests

from apps.collectors.auth import ARM_SCOPE
from apps.collectors.base import CollectorError, ThrottledError, UnauthorisedError

logger = logging.getLogger(__name__)

ARM = "https://management.azure.com"
TIMEOUT_SECONDS = 60

#: Responses meaning "this provider was never used here", which for an
#: assessment is the same as "nothing of this kind is deployed".
_ABSENT_CODES = {
    "MissingSubscriptionRegistration",
    "NoRegisteredProviderFound",
    "SubscriptionNotRegistered",
    "ResourceNotFound",
    "ResourceGroupNotFound",
}


def arm_get(credential, path: str, api_version: str) -> dict | None:
    """GET one ARM resource or collection page. None when the provider is absent."""
    url = path if path.startswith("http") else f"{ARM}{path}"
    params = None if "api-version=" in url else {"api-version": api_version}
    token = credential.get_token(ARM_SCOPE).token
    response = requests.get(
        url,
        params=params,
        headers={"Authorization": f"Bearer {token}"},
        timeout=TIMEOUT_SECONDS,
    )
    if response.status_code in (401, 403):
        raise UnauthorisedError(
            f"ARM refused {path}: {_error_code(response)}",
            missing_roles=["Reader @ Tenant Root Group"],
            remediation="Grant the CPS application Reader at Tenant Root Group scope.",
        )
    if response.status_code == 429:
        raise ThrottledError(
            f"ARM throttled {path}", retry_after=int(response.headers.get("Retry-After", 30))
        )
    if response.status_code in (400, 404, 409) and _error_code(response) in _ABSENT_CODES:
        return None
    if response.status_code == 404:
        return None
    if response.status_code >= 400:
        raise CollectorError(f"ARM {response.status_code} on {path}: {response.text[:500]}")
    return response.json()


def arm_list(credential, path: str, api_version: str, *, max_pages: int = 50) -> list[dict]:
    """Every item in an ARM collection, following nextLink."""
    items: list[dict] = []
    page = arm_get(credential, path, api_version)
    pages = 0
    while page:
        items.extend(page.get("value") or [])
        pages += 1
        next_link = page.get("nextLink")
        if not next_link or pages >= max_pages:
            if next_link:
                logger.warning("Stopped paging %s at %d pages.", path, max_pages)
            break
        page = arm_get(credential, next_link, api_version)
    return items


def _error_code(response) -> str:
    try:
        return (response.json().get("error") or {}).get("code") or ""
    except ValueError:
        return ""


def props(resource: dict) -> dict:
    """ARM puts nearly everything interesting under ``properties``."""
    return resource.get("properties") or {}
