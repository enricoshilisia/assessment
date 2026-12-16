"""Evidence records and consultant assertions. BUILD_PLAN §5.9, §6.10."""

from django.conf import settings
from django.db import models

from apps.core.models import EvidenceSource, TimeStampedModel


class Evidence(TimeStampedModel):
    """One fact about one tenant, attributable to a source and a timestamp.

    Evidence is written for every canonical control the collected data can
    answer — not only those a current assessment covers (§2.4). That surplus is
    exactly what produces latent findings (§9c).
    """

    tenant = models.ForeignKey(
        "customers.CustomerTenant", on_delete=models.CASCADE, related_name="evidence"
    )
    canonical_control = models.ForeignKey(
        "taxonomy.CanonicalControl",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_index=True,
        related_name="evidence",
    )
    control = models.ForeignKey(
        "catalog.Control",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="evidence",
    )
    source = models.CharField(max_length=16, choices=EvidenceSource.choices)
    collector_result = models.ForeignKey(
        "collectors.CollectorResult",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="evidence",
    )
    payload = models.JSONField(default=dict)
    # Recorded so the report's provenance annex can cite endpoint and time (§1.3).
    endpoint = models.CharField(max_length=300, blank=True)
    stated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stated_evidence",
        help_text="Set for consultant assertions.",
    )
    collected_at = models.DateTimeField()
    # Supersession, never deletion — a reassessment must be able to show what
    # changed, which requires the superseded value to survive.
    is_current = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["-collected_at"]
        indexes = [
            models.Index(fields=["tenant", "canonical_control", "is_current"]),
            models.Index(fields=["tenant", "is_current", "-collected_at"]),
        ]
        verbose_name_plural = "evidence"

    def __str__(self):
        label = self.canonical_control.code if self.canonical_control else "unmapped"
        return f"{label} for {self.tenant} ({self.source})"

    def supersede(self) -> None:
        self.is_current = False
        self.save(update_fields=["is_current", "updated_at"])


class ConsultantAssertion(TimeStampedModel):
    """The non-API 20%. BUILD_PLAN §1.2, §6.10.

    A short internal form, never sent to the customer, no portal. Each entry is
    attributed to the consultant who made it and appears in the report marked
    "Stated" with the date.
    """

    #: The §6.10 field set. Kept as data so the form and the report annex are
    #: generated from one definition.
    FIELDS = [
        ("exit_rights", "Contractual exit rights and notice period"),
        ("dpa_signed", "DPA signed with each major processor"),
        ("subprocessor_list", "Sub-processor list obtained"),
        ("dpia_performed", "DPIA performed for the Copilot deployment"),
        ("regulator_registration", "Data protection registration with the national regulator"),
        ("dpo_named", "Named Data Protection Officer"),
        ("onprem_locations", "On-premises facility locations"),
        ("legal_entity", "Legal entity and data controller designation"),
        ("cyber_insurance", "Cyber insurance in place"),
        ("ir_plan_tested", "Incident response plan tested"),
        ("awareness_training", "Staff security awareness training completion rate"),
        ("bcp_cloud_exit", "Business continuity plan covering cloud provider withdrawal"),
        # Digital sovereignty (Phase 8). Each is phrased so "yes" is the
        # protected position; the detail field carries the specifics.
        (
            "m365_data_location",
            "Microsoft 365 data location confirmed acceptable (admin centre › Data location)",
        ),
        ("foreign_reach_assessed", "Foreign legal reach over the provider assessed and accepted"),
        ("transfer_safeguards", "Cross-border transfer basis and safeguards documented"),
        ("break_glass_in_country", "Emergency access accounts held by staff in-country"),
        ("data_export_tested", "Bulk data export from Microsoft 365 and Azure tested"),
        ("ai_terms_reviewed", "AI service data-processing and residency terms reviewed"),
    ]

    engagement = models.ForeignKey(
        "engagements.Engagement", on_delete=models.CASCADE, related_name="assertions"
    )
    field_key = models.CharField(max_length=40, choices=FIELDS)
    canonical_control = models.ForeignKey(
        "taxonomy.CanonicalControl",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assertions",
    )
    answer = models.CharField(max_length=20, blank=True, help_text='"yes", "no", "unknown"')
    detail = models.TextField(blank=True)
    as_of = models.DateField(null=True, blank=True, help_text="Date the fact was established.")
    stated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="assertions"
    )

    class Meta:
        ordering = ["engagement", "field_key"]
        unique_together = [("engagement", "field_key")]

    def __str__(self):
        return f"{self.get_field_key_display()} — {self.answer or 'unanswered'}"

    def to_payload(self) -> dict:
        """Shaped so scoring rules read assertions exactly as they read collectors."""
        return {
            "answer": self.answer,
            "is_yes": self.answer == "yes",
            "is_no": self.answer == "no",
            "is_unknown": self.answer in ("", "unknown"),
            "detail": self.detail,
            "as_of": self.as_of.isoformat() if self.as_of else None,
        }
