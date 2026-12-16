"""Seed countries and the regulatory instrument SKELETON. BUILD_PLAN §5.6, §15.

IMPORTANT — read before using this output in a client deliverable.

The plan is explicit: "Verify every entry against the current official text
before publication. Do not seed from memory or secondary summaries."

This command therefore creates the *structure* — country rows, and a stub
Regulation row per instrument with its citation URL — and deliberately leaves
``last_verified`` NULL. Every stub is consequently reported as stale by
``flag_stale_regulations`` and appears on the Practice Lead's staleness report
until somebody has checked it against the official text and set the field.

The obligation text on JurisdictionRequirement is intentionally NOT seeded. That
is the part that ends up quoted in a report, and it must be written by a person
who has read the current instrument.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.jurisdictions.models import Country, Regulation, RegulationDomain

COUNTRIES = [
    ("KE", "Kenya", "East Africa", "KES", True),
    ("UG", "Uganda", "East Africa", "UGX", True),
    ("TZ", "Tanzania", "East Africa", "TZS", True),
    ("RW", "Rwanda", "East Africa", "RWF", False),
    ("NG", "Nigeria", "West Africa", "NGN", False),
    ("GH", "Ghana", "West Africa", "GHS", False),
    ("ZA", "South Africa", "Southern Africa", "ZAR", False),
    ("ET", "Ethiopia", "East Africa", "ETB", False),
    ("GB", "United Kingdom", "Europe", "GBP", False),
    ("IE", "Ireland", "Europe", "EUR", False),
    ("NL", "Netherlands", "Europe", "EUR", False),
    ("US", "United States", "North America", "USD", False),
    ("AE", "United Arab Emirates", "Middle East", "AED", False),
]

# (iso2, short_name, full_title, regulator, domain, citation_url)
# Titles and regulators only — no substantive obligation text. See the docstring.
REGULATIONS = [
    (
        "KE",
        "Data Protection Act 2019",
        "The Data Protection Act, 2019 (No. 24 of 2019)",
        "Office of the Data Protection Commissioner",
        RegulationDomain.DATA_PROTECTION,
        "https://www.odpc.go.ke/",
    ),
    (
        "KE",
        "Data Protection (General) Regulations 2021",
        "The Data Protection (General) Regulations, 2021",
        "Office of the Data Protection Commissioner",
        RegulationDomain.DATA_PROTECTION,
        "https://www.odpc.go.ke/",
    ),
    (
        "KE",
        "Computer Misuse and Cybercrimes Act 2018",
        "The Computer Misuse and Cybercrimes Act, 2018 (No. 5 of 2018)",
        "National Computer and Cybercrimes Co-ordination Committee",
        RegulationDomain.CYBER,
        "",
    ),
    (
        "KE",
        "CBK Guidance on Cybersecurity",
        "Central Bank of Kenya guidance for institutions it regulates",
        "Central Bank of Kenya",
        RegulationDomain.SECTOR,
        "https://www.centralbank.go.ke/",
    ),
    (
        "UG",
        "Data Protection and Privacy Act 2019",
        "The Data Protection and Privacy Act, 2019",
        "Personal Data Protection Office",
        RegulationDomain.DATA_PROTECTION,
        "",
    ),
    (
        "UG",
        "Data Protection and Privacy Regulations 2021",
        "The Data Protection and Privacy Regulations, 2021",
        "Personal Data Protection Office",
        RegulationDomain.DATA_PROTECTION,
        "",
    ),
    (
        "TZ",
        "Personal Data Protection Act 2022",
        "The Personal Data Protection Act, 2022",
        "Personal Data Protection Commission",
        RegulationDomain.DATA_PROTECTION,
        "",
    ),
    (
        "RW",
        "Law 058/2021",
        "Law No. 058/2021 relating to the protection of personal data and privacy",
        "National Cyber Security Authority",
        RegulationDomain.DATA_PROTECTION,
        "",
    ),
    (
        "NG",
        "Nigeria Data Protection Act 2023",
        "Nigeria Data Protection Act, 2023",
        "Nigeria Data Protection Commission",
        RegulationDomain.DATA_PROTECTION,
        "",
    ),
    (
        "GH",
        "Data Protection Act 2012",
        "Data Protection Act, 2012 (Act 843)",
        "Data Protection Commission",
        RegulationDomain.DATA_PROTECTION,
        "",
    ),
    (
        "ZA",
        "POPIA",
        "Protection of Personal Information Act, 2013 (Act No. 4 of 2013)",
        "Information Regulator",
        RegulationDomain.DATA_PROTECTION,
        "",
    ),
]


class Command(BaseCommand):
    help = "Seed countries and regulation stubs. Every stub requires human verification."

    @transaction.atomic
    def handle(self, *args, **options):
        for iso2, name, region, currency, supported in COUNTRIES:
            Country.objects.update_or_create(
                iso2=iso2,
                defaults={
                    "name": name,
                    "region": region,
                    "currency_code": currency,
                    "is_supported": supported,
                },
            )

        countries = {c.iso2: c for c in Country.objects.all()}
        created = 0

        for iso2, short_name, full_title, regulator, domain, url in REGULATIONS:
            _, was_created = Regulation.objects.update_or_create(
                country=countries[iso2],
                short_name=short_name,
                defaults={
                    "full_title": full_title,
                    "regulator": regulator,
                    "domain": domain,
                    "citation_url": url,
                    "summary": (
                        "STUB — not yet verified against the official text. "
                        "Do not cite in a client deliverable until a Practice Lead "
                        "has confirmed the current wording and set last_verified."
                    ),
                    # Left NULL deliberately: every row must surface on the
                    # staleness report until a human has checked it (§15).
                    "last_verified": None,
                },
            )
            created += was_created

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {len(COUNTRIES)} countries and {len(REGULATIONS)} regulation stubs "
                f"({created} new)."
            )
        )
        self.stdout.write(
            self.style.WARNING(
                "All regulation rows are unverified by design and will appear on the "
                "staleness report. Obligation text for JurisdictionRequirement has NOT been "
                "seeded — it must be written against the current official instrument before "
                "any sovereignty report is issued."
            )
        )
