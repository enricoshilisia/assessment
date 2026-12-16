"""Regulatory overlay. BUILD_PLAN §5.6.

The same technical fact must produce the correct legal finding in Kenya, Uganda,
Tanzania and beyond. That mapping lives here as content, never as a code branch.
"""

from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStampedModel


class Country(models.Model):
    iso2 = models.CharField(max_length=2, unique=True)
    name = models.CharField(max_length=120)
    region = models.CharField(max_length=80, blank=True)
    currency_code = models.CharField(max_length=3, blank=True)
    is_supported = models.BooleanField(
        default=False, help_text="Whether CPS has verified regulatory content for this country."
    )

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "countries"

    def __str__(self):
        return self.name


class RegulationDomain(models.TextChoices):
    DATA_PROTECTION = "data_protection", "Data protection"
    CYBER = "cyber", "Cybersecurity"
    SECTOR = "sector", "Sector-specific"
    AI = "ai", "AI governance"
    CLOUD = "cloud", "Cloud / localisation"


class Regulation(TimeStampedModel):
    country = models.ForeignKey(Country, on_delete=models.CASCADE, related_name="regulations")
    short_name = models.CharField(max_length=120)
    full_title = models.CharField(max_length=400)
    regulator = models.CharField(max_length=200, blank=True)
    citation_url = models.URLField(blank=True)
    domain = models.CharField(max_length=32, choices=RegulationDomain.choices)
    effective_date = models.DateField(null=True, blank=True)
    superseded_by = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="supersedes"
    )
    summary = models.TextField(blank=True)

    # BUILD_PLAN §15: content maintenance is a product commitment. A sovereignty
    # report citing a repealed provision destroys credibility with exactly the
    # buyers this targets.
    last_verified = models.DateField(null=True, blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="verified_regulations",
    )

    class Meta:
        ordering = ["country__name", "short_name"]
        unique_together = [("country", "short_name")]

    def __str__(self):
        return f"{self.short_name} ({self.country.iso2})"

    @property
    def is_current(self) -> bool:
        return self.superseded_by_id is None

    @property
    def is_stale(self) -> bool:
        """Unverified for longer than the §15 review window."""
        if self.last_verified is None:
            return True
        cutoff = timezone.now().date() - timedelta(days=settings.REGULATION_STALE_DAYS)
        return self.last_verified < cutoff

    @property
    def days_since_verified(self) -> int | None:
        if self.last_verified is None:
            return None
        return (timezone.now().date() - self.last_verified).days


class JurisdictionRequirement(TimeStampedModel):
    """Binds a canonical control to a statutory obligation in one country.

    This is what makes an identical technical estate score differently in Kenya
    and Tanzania (BUILD_PLAN §9 Phase 4 exit criteria).
    """

    canonical = models.ForeignKey(
        "taxonomy.CanonicalControl", on_delete=models.CASCADE, related_name="jurisdiction_reqs"
    )
    country = models.ForeignKey(Country, on_delete=models.CASCADE, related_name="requirements")
    regulation = models.ForeignKey(
        Regulation, on_delete=models.SET_NULL, null=True, blank=True, related_name="requirements"
    )
    obligation = models.TextField(help_text="What the law requires, in plain language.")
    citation = models.CharField(
        max_length=300, blank=True, help_text="e.g. 'Data Protection Act 2019, s.48'"
    )
    weight_multiplier = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        default=1.0,
        help_text="Applied to the control's score in this country.",
    )
    is_mandatory = models.BooleanField(
        default=False,
        help_text="A failed mandatory obligation escalates severity and blocks its pillar.",
    )
    # A proposed row records that a law probably bears on a control, without
    # anyone having confirmed which provision or what it says. It is listed for
    # review and never applied to a finding: obligation text is never written
    # from memory (CLAUDE.md), so nothing reaches a report until a person has
    # checked the statute, written the obligation and cleared this flag.
    is_proposed = models.BooleanField(
        default=False,
        help_text="Suggested mapping awaiting legal verification. Never applied to findings.",
    )

    class Meta:
        ordering = ["country__name", "canonical__code"]
        unique_together = [("canonical", "country")]
        indexes = [models.Index(fields=["country", "canonical"])]

    def __str__(self):
        return f"{self.canonical.code} in {self.country.iso2}"

    def render_obligation(self) -> str:
        """The note that appears against the finding in the report."""
        parts = [self.obligation.strip()]
        if self.citation:
            parts.append(f"({self.citation})")
        if self.regulation and self.regulation.regulator:
            parts.append(f"Regulator: {self.regulation.regulator}.")
        return " ".join(parts)
