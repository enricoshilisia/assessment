"""Power Platform environment residency. BUILD_PLAN §6.8.

Every Power Apps, Power Automate, Dataverse and Copilot Studio asset lives in an
environment, and each environment sits in one geography chosen when it was
created — often by whoever clicked first, and often not where the tenant's
other data lives.

The Power Platform admin API is neither Graph nor ARM. App-only access works
only once a Power Platform administrator has registered the CPS application as
a management application; until then this collector reports unauthorised with
that instruction, rather than an empty estate.
"""

from __future__ import annotations

import requests

from apps.collectors.auth import tier_a_credential
from apps.collectors.azure.reference import home_country
from apps.collectors.base import BaseCollector, CollectorError, UnauthorisedError
from apps.collectors.registry import register_collector
from apps.core.models import AuthTier

POWER_PLATFORM_SCOPE = "https://service.powerapps.com/.default"
ENVIRONMENTS_URL = (
    "https://api.bap.microsoft.com/providers/Microsoft.BusinessAppPlatform/scopes/admin/"
    "environments?api-version=2020-10-01"
)

#: Power Platform geography → country, where the geography is one country.
#: Multi-country geographies (Europe, Asia, South America) map to None: the
#: environment is outside any single home country, but which one is unknown.
GEOGRAPHY_COUNTRY = {
    "unitedstates": "US",
    "canada": "CA",
    "unitedkingdom": "GB",
    "france": "FR",
    "germany": "DE",
    "switzerland": "CH",
    "norway": "NO",
    "sweden": "SE",
    "india": "IN",
    "japan": "JP",
    "korea": "KR",
    "australia": "AU",
    "singapore": "SG",
    "southafrica": "ZA",
    "unitedarabemirates": "AE",
}


def fetch_environments(credential) -> list[dict]:
    """Every environment, following nextLink. Module-level so tests can replace it."""
    token = credential.get_token(POWER_PLATFORM_SCOPE).token
    url, items = ENVIRONMENTS_URL, []
    while url:
        response = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=60)
        if response.status_code in (401, 403):
            raise UnauthorisedError(
                "The Power Platform admin API refused the CPS application.",
                missing_roles=["Power Platform management application registration"],
                remediation=(
                    "A Power Platform administrator in the customer tenant runs, once: "
                    "Add-PowerAppsAccount; New-PowerAppManagementApp -ApplicationId "
                    "<CPS_APP_ID>. Read-only use; no Dataverse access is granted."
                ),
            )
        if response.status_code >= 400:
            raise CollectorError(
                f"Power Platform API {response.status_code}: {response.text[:300]}"
            )
        body = response.json()
        items += body.get("value") or []
        url = body.get("nextLink")
    return items


@register_collector
class PowerPlatformEnvironmentsCollector(BaseCollector):
    key = "power.environments"
    display_name = "Power Platform environment geographies"
    endpoint = "BAP /scopes/admin/environments"
    service = "power_platform"
    auth_tier = AuthTier.A
    required_roles = ["Power Platform management application"]
    answers = ["SOV-003", "AI-002"]
    is_optional = True

    def authenticate(self, consent):
        return tier_a_credential(consent.tenant_guid)

    def collect(self, client, tenant):
        home = home_country(tenant)
        rows = []
        for environment in fetch_environments(client):
            geography = str(environment.get("location") or "").lower()
            properties = environment.get("properties") or {}
            country = GEOGRAPHY_COUNTRY.get(geography)
            rows.append(
                {
                    "name": properties.get("displayName") or environment.get("name"),
                    "geography": geography,
                    "country": country,
                    "sku": properties.get("environmentSku"),
                    "has_dataverse": bool(properties.get("linkedEnvironmentMetadata")),
                    "in_home_country": bool(home) and country == home,
                }
            )

        outside = [r["name"] for r in rows if not r["in_home_country"]]
        return {
            "home_country": home,
            "environment_count": len(rows),
            "geographies": sorted({r["geography"] for r in rows}),
            "environments_outside_home_country": len(outside),
            "environments_outside_home_country_names": outside[:50],
            "dataverse_outside_home_country": sum(
                1 for r in rows if r["has_dataverse"] and not r["in_home_country"]
            ),
            "environments": rows,
        }
