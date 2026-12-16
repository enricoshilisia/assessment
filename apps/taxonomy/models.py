"""The canonical control taxonomy. BUILD_PLAN §2.3, §5.5.

This is the backbone that makes the cross-customer gap dashboard possible.
Each framework speaks its own language; findings roll up only because every
framework control maps to a stable, framework-independent canonical control.
"""

from django.db import models

from apps.core.models import TimeStampedModel


class CanonicalDomain(models.Model):
    code = models.CharField(max_length=8, unique=True)  # IAM, DATA, SOV, NET, OPS, AI
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    # NIST CSF 2.0 function used for grouping on the dashboard (§2.3).
    nist_function = models.CharField(max_length=40, blank=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["order", "code"]

    def __str__(self):
        return f"{self.code} — {self.name}"


class CanonicalControl(TimeStampedModel):
    domain = models.ForeignKey(CanonicalDomain, on_delete=models.PROTECT, related_name="controls")
    code = models.CharField(max_length=16, unique=True)  # "SOV-004"
    name = models.CharField(max_length=250)
    description = models.TextField(blank=True)

    # Built from published bases so the taxonomy is defensible (§2.3).
    cis_ref = models.CharField(max_length=60, blank=True, verbose_name="CIS Controls v8 ref")
    nist_csf_ref = models.CharField(max_length=60, blank=True, verbose_name="NIST CSF 2.0 ref")

    # BUILD_PLAN §1.2 — roughly 80% of a sovereignty assessment is API-observable.
    # The rest must be a consultant assertion, and the model says so explicitly
    # rather than pretending otherwise.
    is_api_observable = models.BooleanField(default=True)

    class Meta:
        ordering = ["domain__order", "code"]
        indexes = [models.Index(fields=["domain", "code"])]

    def __str__(self):
        return f"{self.code} — {self.name}"


class MappingConfidence(models.TextChoices):
    EXACT = "exact", "Exact"
    PARTIAL = "partial", "Partial"
    RELATED = "related", "Related"


#: Only exact and partial feed portfolio aggregation (§5.5). ``related`` is kept
#: for navigation but excluded from roll-ups so the dashboard does not overstate
#: comparability between frameworks.
AGGREGATABLE_CONFIDENCES = [MappingConfidence.EXACT, MappingConfidence.PARTIAL]


class ControlMapping(TimeStampedModel):
    canonical = models.ForeignKey(
        CanonicalControl, on_delete=models.CASCADE, related_name="mappings"
    )
    control = models.ForeignKey(
        "catalog.Control", on_delete=models.CASCADE, related_name="canonical_mappings"
    )
    confidence = models.CharField(
        max_length=16, choices=MappingConfidence.choices, default=MappingConfidence.EXACT
    )
    note = models.TextField(blank=True)

    class Meta:
        unique_together = [("canonical", "control")]
        ordering = ["canonical__code"]

    def __str__(self):
        return f"{self.canonical.code} ← {self.control.code} ({self.confidence})"

    @property
    def is_aggregatable(self) -> bool:
        return self.confidence in AGGREGATABLE_CONFIDENCES
