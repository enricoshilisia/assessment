"""Propose which canonical controls each launch country's data protection law bears on.

BUILD_PLAN Phase 8 needs JurisdictionRequirement rows before a Kenyan and a
Tanzanian report can differ. Writing what each statute requires is a legal act
this command must not perform (CLAUDE.md: never write obligation text from
memory). So it does the mechanical half only:

- one row per (country, canonical control), linked to that country's principal
  data protection regulation;
- marked ``is_proposed`` and non-mandatory, so the scoring overlay ignores it;
- obligation text that says what to verify, never what the law says.

A reviewer then opens each row, finds the provision, writes the obligation and
citation, decides whether it is mandatory, and clears ``is_proposed``. Only then
does the row reach a finding. Rows that already exist are never touched, so a
verified requirement can never be overwritten by a re-run.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.jurisdictions.models import (
    Country,
    JurisdictionRequirement,
    Regulation,
    RegulationDomain,
)
from apps.taxonomy.models import CanonicalControl

LAUNCH_COUNTRIES = ["KE", "UG", "TZ"]

#: (canonical code, the subject a data protection act typically addresses).
#: Subjects, not obligations: which section applies, and what it requires, is
#: for the reviewer to establish from the statute.
SUBJECTS = [
    ("SOV-001", "where personal data is stored"),
    ("SOV-003", "where personal data is processed"),
    ("SOV-004", "replication of personal data outside the country"),
    ("SOV-032", "the basis and safeguards for transferring personal data abroad"),
    ("SOV-021", "contracts between controllers and processors"),
    ("SOV-023", "data protection impact assessments"),
    ("SOV-024", "registration of controllers or processors with the regulator"),
    ("SOV-025", "designation of a data protection officer"),
    ("DATA-020", "security safeguards, including encryption"),
    ("IAM-001", "security safeguards, including access control"),
    ("OPS-022", "detecting, recording and notifying personal data breaches"),
]

PLACEHOLDER = (
    "PROPOSED — not verified, not legal advice, and never applied to a finding. "
    "{law} may contain provisions on {subject}. To verify: identify the provision, "
    "replace this text with the obligation in plain language, add the citation, decide "
    "whether it is mandatory, and clear 'proposed'."
)


def principal_act(iso2: str):
    """The country's data protection Act, preferred over regulations made under it.

    Requirements hang off the parent statute; subsidiary regulations are a
    citation the reviewer adds when verifying, not the anchor.
    """
    candidates = list(
        Regulation.objects.filter(
            country__iso2=iso2,
            domain=RegulationDomain.DATA_PROTECTION,
            superseded_by__isnull=True,
        ).order_by("effective_date", "short_name")
    )
    acts = [r for r in candidates if "regulation" not in r.short_name.lower()]
    return (acts or candidates or [None])[0]


class Command(BaseCommand):
    help = "Create proposed (unverified) jurisdiction requirements for the launch countries."

    def add_arguments(self, parser):
        parser.add_argument(
            "--country",
            action="append",
            help="ISO2 code; repeatable. Defaults to the launch countries (KE, UG, TZ).",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        codes = [c.upper() for c in (options.get("country") or LAUNCH_COUNTRIES)]
        canonicals = {c.code: c for c in CanonicalControl.objects.filter(code__in=dict(SUBJECTS))}
        missing = sorted(set(dict(SUBJECTS)) - set(canonicals))
        if missing:
            self.stdout.write(
                self.style.WARNING(f"Run seed_taxonomy first; missing: {', '.join(missing)}")
            )

        for iso2 in codes:
            country = Country.objects.filter(iso2=iso2).first()
            regulation = principal_act(iso2)
            if country is None or regulation is None:
                self.stdout.write(
                    self.style.WARNING(
                        f"  {iso2}: no country or data protection act; run seed_jurisdictions"
                    )
                )
                continue

            created = kept = 0
            for code, subject in SUBJECTS:
                canonical = canonicals.get(code)
                if canonical is None:
                    continue
                _, was_created = JurisdictionRequirement.objects.get_or_create(
                    canonical=canonical,
                    country=country,
                    defaults={
                        "regulation": regulation,
                        "obligation": PLACEHOLDER.format(
                            law=regulation.full_title, subject=subject
                        ),
                        "is_proposed": True,
                        "is_mandatory": False,
                    },
                )
                created += was_created
                kept += not was_created

            self.stdout.write(
                self.style.SUCCESS(
                    f"  {iso2}: {created} proposed against {regulation.short_name}, "
                    f"{kept} existing left untouched."
                )
            )
        self.stdout.write(
            "Proposed rows are never applied to findings. Verify each in the admin "
            "(Jurisdiction requirements, filter 'proposed') before it can affect a report."
        )
