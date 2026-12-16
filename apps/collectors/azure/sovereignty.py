"""Where Azure data is copied, processed and carried — the sovereignty collectors.

Residency is rarely broken by where a resource is created. It is broken by
what the platform does afterwards: a geo-redundant backup, a SQL backup
storage setting nobody chose, a "Global" model deployment that may process a
prompt on another continent. These collectors read those settings directly.

Each payload names the customer's home country, so a scoring rule can say
"outside Kenya" rather than merely list regions.
"""

from apps.collectors.registry import register_collector

from .base import AzureCollector
from .reference import country_for_region, crosses_border, home_country, paired_region
from .rest import arm_list, props

SQL_API = "2021-11-01"
RECOVERY_API = "2023-04-01"
DATA_PROTECTION_API = "2024-04-01"
COGNITIVE_API = "2024-10-01"
NETWORK_API = "2024-05-01"


def _outside(region: str | None, home: str) -> bool:
    """Outside the home country. An unmapped region is not assumed either way."""
    country = country_for_region(region)
    return bool(home) and country is not None and country != home


@register_collector
class SqlResidencyCollector(AzureCollector):
    key = "azure.sql_residency"
    display_name = "SQL geo-replication and backup redundancy"
    endpoint = "/subscriptions/{id}/providers/Microsoft.Sql/servers"
    answers = ["SOV-004", "SOV-007", "DATA-011"]

    def collect(self, client, tenant):
        home = home_country(tenant)
        databases, replicas, geo_backups = [], [], []

        for subscription in self.subscriptions_in_scope(tenant):
            servers = arm_list(
                client,
                f"/subscriptions/{subscription.subscription_id}/providers/Microsoft.Sql/servers",
                SQL_API,
            )
            for server in servers:
                location = server.get("location")
                for group in arm_list(client, f"{server.get('id')}/failoverGroups", SQL_API):
                    for partner in props(group).get("partnerServers") or []:
                        replicas.append(
                            {
                                "server": server.get("name"),
                                "from": location,
                                "to": partner.get("location"),
                                "crosses_border": crosses_border(location, partner.get("location")),
                            }
                        )
                for database in arm_list(client, f"{server.get('id')}/databases", SQL_API):
                    if database.get("name") == "master":
                        continue
                    redundancy = props(database).get("currentBackupStorageRedundancy") or props(
                        database
                    ).get("requestedBackupStorageRedundancy")
                    row = {
                        "server": server.get("name"),
                        "database": database.get("name"),
                        "location": location,
                        "backup_redundancy": redundancy,
                    }
                    databases.append(row)
                    # Geo backup storage copies every backup to the paired
                    # region — the SQL equivalent of a GRS storage account, and
                    # the default for many databases.
                    if str(redundancy).startswith("Geo"):
                        row["backup_to"] = paired_region(location)
                        row["crosses_border"] = crosses_border(location, paired_region(location))
                        geo_backups.append(row)

        cross_border_backups = [r for r in geo_backups if r["crosses_border"]]
        return {
            "home_country": home,
            "database_count": len(databases),
            "geo_backup_count": len(geo_backups),
            "cross_border_backup_count": len(cross_border_backups),
            "cross_border_backups": [
                f"{r['server']}/{r['database']}" for r in cross_border_backups
            ],
            "failover_replica_count": len(replicas),
            "cross_border_replica_count": sum(1 for r in replicas if r["crosses_border"]),
            "cross_border_replicas": [
                f"{r['server']} → {r['to']}" for r in replicas if r["crosses_border"]
            ],
            "databases_outside_home_country": sum(
                1 for r in databases if _outside(r["location"], home)
            ),
        }


@register_collector
class BackupResidencyCollector(AzureCollector):
    key = "azure.backup_residency"
    display_name = "Backup vault redundancy and region"
    endpoint = "/subscriptions/{id}/providers/Microsoft.RecoveryServices/vaults"
    answers = ["SOV-007", "OPS-030"]

    def collect(self, client, tenant):
        home = home_country(tenant)
        vaults = []
        for subscription in self.subscriptions_in_scope(tenant):
            base = f"/subscriptions/{subscription.subscription_id}/providers"
            for vault in arm_list(
                client, f"{base}/Microsoft.RecoveryServices/vaults", RECOVERY_API
            ):
                redundancy = props(vault).get("redundancySettings") or {}
                vaults.append(
                    {
                        "name": vault.get("name"),
                        "kind": "recovery_services",
                        "location": vault.get("location"),
                        "geo_redundant": redundancy.get("standardTierStorageRedundancy")
                        == "GeoRedundant",
                        "cross_region_restore": redundancy.get("crossRegionRestore") == "Enabled",
                    }
                )
            for vault in arm_list(
                client, f"{base}/Microsoft.DataProtection/backupVaults", DATA_PROTECTION_API
            ):
                storage = props(vault).get("storageSettings") or []
                vaults.append(
                    {
                        "name": vault.get("name"),
                        "kind": "backup",
                        "location": vault.get("location"),
                        "geo_redundant": any(s.get("type") == "GeoRedundant" for s in storage),
                        "cross_region_restore": False,
                    }
                )

        for vault in vaults:
            vault["copies_to"] = (
                paired_region(vault["location"]) if vault["geo_redundant"] else None
            )
            vault["crosses_border"] = bool(vault["copies_to"]) and crosses_border(
                vault["location"], vault["copies_to"]
            )

        crossing = [v["name"] for v in vaults if v["crosses_border"]]
        return {
            "home_country": home,
            "vault_count": len(vaults),
            "geo_redundant_count": sum(1 for v in vaults if v["geo_redundant"]),
            "cross_border_vault_count": len(crossing),
            "cross_border_vaults": crossing,
            "vaults_outside_home_country": sum(1 for v in vaults if _outside(v["location"], home)),
            "vaults": vaults,
        }


@register_collector
class AiResidencyCollector(AzureCollector):
    """Where prompts and completions are processed, not just where the resource sits."""

    key = "azure.ai_residency"
    display_name = "Azure OpenAI and AI Services processing location"
    endpoint = "/subscriptions/{id}/providers/Microsoft.CognitiveServices/accounts"
    answers = ["AI-002", "SOV-003"]

    #: Deployment SKUs whose processing is not pinned to the resource's region.
    GLOBAL = ("Global",)
    DATA_ZONE = ("DataZone",)

    def collect(self, client, tenant):
        home = home_country(tenant)
        accounts, deployments = [], []
        for subscription in self.subscriptions_in_scope(tenant):
            for account in arm_list(
                client,
                f"/subscriptions/{subscription.subscription_id}/providers/"
                f"Microsoft.CognitiveServices/accounts",
                COGNITIVE_API,
            ):
                if str(account.get("kind", "")).lower() not in ("openai", "aiservices"):
                    continue
                accounts.append(
                    {
                        "name": account.get("name"),
                        "location": account.get("location"),
                        "country": country_for_region(account.get("location")),
                    }
                )
                for deployment in arm_list(
                    client, f"{account.get('id')}/deployments", COGNITIVE_API
                ):
                    sku = str((deployment.get("sku") or {}).get("name") or "")
                    deployments.append(
                        {
                            "account": account.get("name"),
                            "name": deployment.get("name"),
                            "sku": sku,
                            "scope": "global"
                            if sku.startswith(self.GLOBAL)
                            else "data_zone"
                            if sku.startswith(self.DATA_ZONE)
                            else "regional",
                        }
                    )

        global_ = [f"{d['account']}/{d['name']}" for d in deployments if d["scope"] == "global"]
        return {
            "home_country": home,
            "account_count": len(accounts),
            "deployment_count": len(deployments),
            "global_deployment_count": len(global_),
            "global_deployments": global_,
            "data_zone_deployment_count": sum(1 for d in deployments if d["scope"] == "data_zone"),
            "accounts_outside_home_country": sum(
                1 for a in accounts if _outside(a["location"], home)
            ),
            "account_countries": sorted({a["country"] for a in accounts if a["country"]}),
            "accounts": accounts,
        }


@register_collector
class ConnectivityCollector(AzureCollector):
    key = "azure.connectivity"
    display_name = "Private connectivity paths"
    endpoint = "/subscriptions/{id}/providers/Microsoft.Network/expressRouteCircuits"
    answers = ["NET-003", "SOV-003"]

    def collect(self, client, tenant):
        circuits = []
        for subscription in self.subscriptions_in_scope(tenant):
            for circuit in arm_list(
                client,
                f"/subscriptions/{subscription.subscription_id}/providers/"
                f"Microsoft.Network/expressRouteCircuits",
                NETWORK_API,
            ):
                provider = props(circuit).get("serviceProviderProperties") or {}
                circuits.append(
                    {
                        "name": circuit.get("name"),
                        "provider": provider.get("serviceProviderName"),
                        # A city name, not a region: where traffic enters
                        # Microsoft's network, which may be in another country.
                        "peering_location": provider.get("peeringLocation"),
                    }
                )
        return {
            "expressroute_count": len(circuits),
            "peering_locations": sorted(
                {c["peering_location"] for c in circuits if c["peering_location"]}
            ),
            "providers": sorted({c["provider"] for c in circuits if c["provider"]}),
            "circuits": circuits,
        }
