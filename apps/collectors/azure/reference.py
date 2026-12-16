"""Azure region reference data. BUILD_PLAN §6.3, §9 Phase 6a.

A ``Standard_GRS`` storage account silently replicates to its paired region — a
fact almost no customer knows and no self-assessment ever surfaces. Determining
whether that crosses a national border needs region → country → pair mapping.

Region pairings are published by Microsoft and change rarely, but they DO change.
Treat this table as content to verify, not as a constant.
"""

#: Azure region → ISO 3166-1 alpha-2 country of the physical datacentre.
REGION_COUNTRY: dict[str, str] = {
    # Africa
    "southafricanorth": "ZA",
    "southafricawest": "ZA",
    # Europe
    "northeurope": "IE",
    "westeurope": "NL",
    "uksouth": "GB",
    "ukwest": "GB",
    "francecentral": "FR",
    "francesouth": "FR",
    "germanywestcentral": "DE",
    "germanynorth": "DE",
    "switzerlandnorth": "CH",
    "switzerlandwest": "CH",
    "norwayeast": "NO",
    "norwaywest": "NO",
    "swedencentral": "SE",
    "polandcentral": "PL",
    "italynorth": "IT",
    "spaincentral": "ES",
    # Middle East
    "uaenorth": "AE",
    "uaecentral": "AE",
    "qatarcentral": "QA",
    "israelcentral": "IL",
    # Americas
    "eastus": "US",
    "eastus2": "US",
    "westus": "US",
    "westus2": "US",
    "westus3": "US",
    "centralus": "US",
    "northcentralus": "US",
    "southcentralus": "US",
    "westcentralus": "US",
    "canadacentral": "CA",
    "canadaeast": "CA",
    "brazilsouth": "BR",
    "brazilsoutheast": "BR",
    "mexicocentral": "MX",
    "chilecentral": "CL",
    # Asia Pacific
    "eastasia": "HK",
    "southeastasia": "SG",
    "japaneast": "JP",
    "japanwest": "JP",
    "koreacentral": "KR",
    "koreasouth": "KR",
    "australiaeast": "AU",
    "australiasoutheast": "AU",
    "australiacentral": "AU",
    "australiacentral2": "AU",
    "centralindia": "IN",
    "southindia": "IN",
    "westindia": "IN",
    "indonesiacentral": "ID",
    "malaysiawest": "MY",
    "newzealandnorth": "NZ",
}

#: Published Azure region pairs. A geo-replicated resource in the key region
#: asynchronously replicates to the paired region.
PAIRED_REGIONS: dict[str, str] = {
    "southafricanorth": "southafricawest",
    "southafricawest": "southafricanorth",
    "northeurope": "westeurope",
    "westeurope": "northeurope",
    "uksouth": "ukwest",
    "ukwest": "uksouth",
    "francecentral": "francesouth",
    "francesouth": "francecentral",
    "germanywestcentral": "germanynorth",
    "germanynorth": "germanywestcentral",
    "switzerlandnorth": "switzerlandwest",
    "switzerlandwest": "switzerlandnorth",
    "norwayeast": "norwaywest",
    "norwaywest": "norwayeast",
    "swedencentral": "swedensouth",
    "uaenorth": "uaecentral",
    "uaecentral": "uaenorth",
    "eastus": "westus",
    "westus": "eastus",
    "eastus2": "centralus",
    "centralus": "eastus2",
    "westus2": "westcentralus",
    "westcentralus": "westus2",
    "westus3": "eastus",
    "northcentralus": "southcentralus",
    "southcentralus": "northcentralus",
    "canadacentral": "canadaeast",
    "canadaeast": "canadacentral",
    "brazilsouth": "southcentralus",  # crosses to the United States
    "eastasia": "southeastasia",
    "southeastasia": "eastasia",
    "japaneast": "japanwest",
    "japanwest": "japaneast",
    "koreacentral": "koreasouth",
    "koreasouth": "koreacentral",
    "australiaeast": "australiasoutheast",
    "australiasoutheast": "australiaeast",
    "australiacentral": "australiacentral2",
    "australiacentral2": "australiacentral",
    "centralindia": "southindia",
    "southindia": "centralindia",
    "westindia": "southindia",
}

#: Storage SKUs that replicate outside the primary region.
GEO_REPLICATED_SKUS = {
    "Standard_GRS",
    "Standard_RAGRS",
    "Standard_GZRS",
    "Standard_RAGZRS",
}

#: Storage SKUs that stay within the primary region.
LOCAL_SKUS = {"Standard_LRS", "Standard_ZRS", "Premium_LRS", "Premium_ZRS"}


def normalise(region: str | None) -> str:
    return (region or "").replace(" ", "").lower()


def country_for_region(region: str | None) -> str | None:
    return REGION_COUNTRY.get(normalise(region))


def paired_region(region: str | None) -> str | None:
    return PAIRED_REGIONS.get(normalise(region))


def crosses_border(primary: str | None, secondary: str | None) -> bool:
    """Whether replication between two regions leaves the country.

    Unknown regions return False rather than a false positive: a new Azure
    region absent from the table must not be reported to a client as a
    cross-border breach. Unknown regions are surfaced separately so the table
    gets updated instead.
    """
    origin, destination = country_for_region(primary), country_for_region(secondary)
    if origin is None or destination is None:
        return False
    return origin != destination


def is_in_country(region: str | None, iso2: str) -> bool:
    country = country_for_region(region)
    return country is not None and country.upper() == (iso2 or "").upper()


def unknown_regions(regions) -> list[str]:
    """Regions absent from the reference table — a content maintenance signal."""
    return sorted(
        {normalise(r) for r in regions if normalise(r) and normalise(r) not in REGION_COUNTRY}
    )


def home_country(tenant) -> str:
    """The customer's country, which every residency question is asked against."""
    country = getattr(getattr(getattr(tenant, "customer", None), "country", None), "iso2", "")
    return (country or "").upper()
