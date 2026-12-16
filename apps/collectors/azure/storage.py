"""Storage residency and encryption. BUILD_PLAN §6.3.

``azure.storage_replication`` is described in the plan as the single
highest-value sovereignty collector, and it is the worked example in §7.
"""

from apps.collectors.registry import register_collector

from .base import AzureCollector
from .reference import (
    GEO_REPLICATED_SKUS,
    country_for_region,
    crosses_border,
    home_country,
    paired_region,
    unknown_regions,
)


@register_collector
class StorageReplicationCollector(AzureCollector):
    key = "azure.storage_replication"
    display_name = "Storage account geo-replication"
    endpoint = "/subscriptions/{id}/providers/Microsoft.Storage/storageAccounts"
    answers = ["SOV-004", "SOV-007", "DATA-011"]

    def collect(self, client, tenant):
        from azure.mgmt.storage import StorageManagementClient

        accounts, geo, cross_border = [], [], []

        for subscription in self.subscriptions_in_scope(tenant):
            storage = StorageManagementClient(client, subscription.subscription_id)
            for account in storage.storage_accounts.list():
                sku = account.sku.name if account.sku else None
                secondary = paired_region(account.location)
                entry = {
                    "name": account.name,
                    "subscription": subscription.display_name,
                    "location": account.location,
                    "country": country_for_region(account.location),
                    "sku": sku,
                    "is_geo": sku in GEO_REPLICATED_SKUS,
                    "paired_region": secondary,
                    "paired_country": country_for_region(secondary),
                    "public_network_access": getattr(account, "public_network_access", None),
                    "allow_blob_public_access": getattr(account, "allow_blob_public_access", None),
                }
                accounts.append(entry)
                if entry["is_geo"]:
                    geo.append(entry)
                    if crosses_border(account.location, secondary):
                        cross_border.append(entry)

        return {
            "total_accounts": len(accounts),
            "geo_replicated": len(geo),
            # The scoring rule reads this key. Collector and scoring stay
            # decoupled: changing the severity threshold is a content edit (§7).
            "cross_border_replicated": len(cross_border),
            "cross_border_detail": cross_border,
            "public_blob_access_accounts": sum(
                1 for a in accounts if a["allow_blob_public_access"]
            ),
            "unknown_regions": unknown_regions(a["location"] for a in accounts),
            "accounts": accounts,
        }


@register_collector
class StorageEncryptionCollector(AzureCollector):
    key = "azure.storage_encryption"
    display_name = "Storage encryption and key control"
    endpoint = "/subscriptions/{id}/providers/Microsoft.Storage/storageAccounts"
    answers = ["DATA-020", "SOV-012"]

    def collect(self, client, tenant):
        from azure.mgmt.storage import StorageManagementClient

        accounts, customer_managed, https_only = [], 0, 0

        for subscription in self.subscriptions_in_scope(tenant):
            storage = StorageManagementClient(client, subscription.subscription_id)
            for account in storage.storage_accounts.list():
                encryption = account.encryption
                key_source = getattr(encryption, "key_source", None) if encryption else None
                # Microsoft.Keyvault means the customer holds the key; the
                # default Microsoft.Storage means the platform does. That is the
                # whole question for key sovereignty.
                is_cmk = key_source == "Microsoft.Keyvault"
                entry = {
                    "name": account.name,
                    "subscription": subscription.display_name,
                    "key_source": key_source,
                    "is_customer_managed": is_cmk,
                    "https_only": bool(getattr(account, "enable_https_traffic_only", False)),
                    "minimum_tls_version": getattr(account, "minimum_tls_version", None),
                    "infrastructure_encryption": bool(
                        getattr(encryption, "require_infrastructure_encryption", False)
                    )
                    if encryption
                    else False,
                }
                accounts.append(entry)
                customer_managed += is_cmk
                https_only += entry["https_only"]

        total = len(accounts)
        return {
            "total_accounts": total,
            "customer_managed_keys": customer_managed,
            "platform_managed_keys": total - customer_managed,
            "cmk_coverage_pct": round(customer_managed / total * 100, 1) if total else 0,
            "https_only_count": https_only,
            "insecure_transport_count": total - https_only,
            "legacy_tls_count": sum(
                1 for a in accounts if a["minimum_tls_version"] in (None, "TLS1_0", "TLS1_1")
            ),
            "accounts": accounts,
        }


@register_collector
class KeyVaultCollector(AzureCollector):
    key = "azure.keyvault"
    display_name = "Key Vault sovereignty"
    endpoint = "/subscriptions/{id}/providers/Microsoft.KeyVault/vaults"
    answers = ["SOV-012", "DATA-021"]

    def collect(self, client, tenant):
        from azure.mgmt.keyvault import KeyVaultManagementClient

        vaults, unprotected = [], 0

        for subscription in self.subscriptions_in_scope(tenant):
            kv = KeyVaultManagementClient(client, subscription.subscription_id)
            for vault in kv.vaults.list_by_subscription():
                properties = vault.properties
                purge_protection = bool(getattr(properties, "enable_purge_protection", False))
                entry = {
                    "name": vault.name,
                    "subscription": subscription.display_name,
                    "location": vault.location,
                    "country": country_for_region(vault.location),
                    "sku": getattr(getattr(properties, "sku", None), "name", None),
                    # Premium is HSM-backed; Standard is software-protected.
                    "is_hsm_backed": getattr(getattr(properties, "sku", None), "name", "")
                    == "premium",
                    "purge_protection": purge_protection,
                    "soft_delete": bool(getattr(properties, "enable_soft_delete", False)),
                    "rbac_authorization": bool(
                        getattr(properties, "enable_rbac_authorization", False)
                    ),
                    "public_network_access": getattr(properties, "public_network_access", None),
                }
                vaults.append(entry)
                # Without purge protection a deleted vault — and every key in it —
                # can be permanently destroyed inside the retention window.
                unprotected += not purge_protection

        home = home_country(tenant)
        outside = [v["name"] for v in vaults if home and v["country"] != home]
        return {
            "vault_count": len(vaults),
            "home_country": home,
            # A key held abroad is a key another jurisdiction can reach.
            "vaults_outside_home_country": len(outside),
            "vaults_outside_home_country_names": outside[:50],
            "hsm_backed_count": sum(1 for v in vaults if v["is_hsm_backed"]),
            "without_purge_protection": unprotected,
            "publicly_accessible": sum(
                1 for v in vaults if v["public_network_access"] == "Enabled"
            ),
            "distinct_countries": sorted({v["country"] for v in vaults if v["country"]}),
            "vaults": vaults,
        }
