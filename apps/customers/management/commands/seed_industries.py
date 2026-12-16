"""Seed the industry list. BUILD_PLAN §5.2, §9b.

Granularity is deliberate. Industry segments the benchmark peer groups (§12),
and a benchmark is suppressed below five customers — so splitting too finely
means every peer group falls under the threshold and no benchmark ever
displays. These are broad sectors matched to the markets CPS sells into, with
stable codes so a later rename does not silently redefine a peer group.

Idempotent — safe to re-run.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.customers.models import Industry

# (code, name)
INDUSTRIES = [
    ("AGRI", "Agriculture and agribusiness"),
    ("MANU", "Manufacturing and FMCG"),
    ("FSVC", "Banking and financial services"),
    ("INSR", "Insurance"),
    ("SACC", "SACCOs and microfinance"),
    ("TELC", "Telecommunications"),
    ("TECH", "Technology and software"),
    ("RETL", "Retail and distribution"),
    ("LOGI", "Transport and logistics"),
    ("ENER", "Energy, oil and gas"),
    ("MINE", "Mining and extractives"),
    ("CONS", "Construction and real estate"),
    ("HLTH", "Healthcare and pharmaceuticals"),
    ("EDUC", "Education"),
    ("GOVT", "Government and public sector"),
    ("PARA", "Parastatals and state corporations"),
    ("NGO", "NGOs, donors and development"),
    ("PROF", "Professional and legal services"),
    ("HOSP", "Hospitality and tourism"),
    ("MEDIA", "Media and publishing"),
    ("UTIL", "Utilities and water"),
    ("AVIA", "Aviation and airports"),
    ("OTHER", "Other"),
]


class Command(BaseCommand):
    help = "Seed the industry list used for customer classification and benchmarking."

    @transaction.atomic
    def handle(self, *args, **options):
        created = updated = 0
        for code, name in INDUSTRIES:
            _, was_created = Industry.objects.update_or_create(code=code, defaults={"name": name})
            created += was_created
            updated += not was_created

        self.stdout.write(
            self.style.SUCCESS(
                f"Industries seeded: {created} created, {updated} updated "
                f"({Industry.objects.count()} total)."
            )
        )
        self.stdout.write(
            "  Segments benchmark peer groups. Keep the list broad — a benchmark is "
            "suppressed below five customers in a segment."
        )
