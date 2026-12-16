"""Normalised findings, latent findings and overrides. BUILD_PLAN §5.9."""

from django.conf import settings
from django.db import models

from apps.core.models import (
    Effort,
    FindingStatus,
    Level,
    Priority,
    Provenance,
    Severity,
    TimeStampedModel,
)


class Finding(TimeStampedModel):
    assessment = models.ForeignKey(
        "engagements.Assessment", on_delete=models.CASCADE, related_name="findings"
    )
    control = models.ForeignKey(
        "catalog.Control", on_delete=models.PROTECT, related_name="findings"
    )
    # Denormalised deliberately (§5.9): the dashboard queries this constantly,
    # and joining through Control → ControlMapping on every load is the first
    # thing that would fall over at scale.
    canonical_control = models.ForeignKey(
        "taxonomy.CanonicalControl",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_index=True,
        related_name="findings",
    )
    evidence = models.ForeignKey(
        "evidence.Evidence",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="findings",
    )

    machine_score = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    machine_severity = models.CharField(max_length=16, blank=True)
    final_score = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    final_severity = models.CharField(
        max_length=16, choices=Severity.choices, default=Severity.INFO
    )

    provenance = models.CharField(
        max_length=16, choices=Provenance.choices, default=Provenance.VERIFIED
    )
    status = models.CharField(
        max_length=16, choices=FindingStatus.choices, default=FindingStatus.NOT_ASSESSED
    )
    user_impact = models.CharField(max_length=8, choices=Level.choices, blank=True)

    title = models.CharField(max_length=300)
    observation = models.TextField(blank=True)
    recommendation = models.TextField(blank=True)
    jurisdiction_note = models.TextField(blank=True)
    priority = models.CharField(max_length=8, choices=Priority.choices, default=Priority.P3)
    effort = models.CharField(max_length=16, choices=Effort.choices, default=Effort.PROJECT)
    phase = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Roadmap phase number."
    )
    # A failed blocking control caps its pillar at "Not ready" regardless of
    # other scores (§8) — an honest posture verdict, not an average.
    is_blocking = models.BooleanField(default=False)
    is_resolved = models.BooleanField(default=False)
    resolved_at = models.DateTimeField(null=True, blank=True)
    closure_evidence = models.TextField(blank=True)

    ai_narrative = models.TextField(blank=True)
    ai_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_findings",
    )
    ai_reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["assessment", "-final_severity", "control__order"]
        unique_together = [("assessment", "control")]
        indexes = [
            # Named explicitly in §12 as required for dashboard performance.
            models.Index(fields=["canonical_control", "final_severity"]),
            models.Index(fields=["assessment", "final_severity"]),
            models.Index(fields=["is_resolved", "final_severity"]),
        ]

    def __str__(self):
        return f"{self.control.code}: {self.title[:60]}"

    @property
    def is_overridden(self) -> bool:
        return self.overrides.exists()

    @property
    def needs_ai_review(self) -> bool:
        """A report cannot be approved while any AI block is unreviewed (§11)."""
        return bool(self.ai_narrative) and self.ai_reviewed_by_id is None

    #: Chip per status. A failed finding shows its severity instead, which is
    #: the more useful fact. Class names are spelled out here so the Tailwind
    #: build, which scans apps/**/*.py, keeps them in the bundle.
    STATUS_CHIPS = {
        FindingStatus.PASSED: ("chip-ok", "Passed"),
        FindingStatus.INVESTIGATE: ("chip-low", "Investigate"),
        FindingStatus.NOT_LICENSED: ("chip-info", "Not licensed"),
        FindingStatus.NOT_ASSESSED: ("chip-info", "Not assessed"),
    }

    @property
    def status_chip(self) -> str:
        chip = self.STATUS_CHIPS.get(self.status)
        return chip[0] if chip else f"chip-{self.final_severity}"

    @property
    def status_label(self) -> str:
        chip = self.STATUS_CHIPS.get(self.status)
        return chip[1] if chip else self.get_final_severity_display()

    @property
    def is_quick_win(self) -> bool:
        from .services import is_quick_win

        return is_quick_win(self)

    @property
    def severity_rank(self) -> int:
        from apps.core.models import SEVERITY_ORDER

        try:
            return SEVERITY_ORDER.index(self.final_severity)
        except ValueError:
            return 0


class LatentFinding(TimeStampedModel):
    """A gap observed from collected data but outside any current scope. §9c.

    This is the requirement that makes the platform more than a report
    generator: while working one engagement, reveal gaps outside the current
    report. Explicitly excluded from all report generation.
    """

    tenant = models.ForeignKey(
        "customers.CustomerTenant", on_delete=models.CASCADE, related_name="latent_findings"
    )
    canonical_control = models.ForeignKey(
        "taxonomy.CanonicalControl",
        on_delete=models.CASCADE,
        db_index=True,
        related_name="latent_findings",
    )
    evidence = models.ForeignKey(
        "evidence.Evidence", on_delete=models.CASCADE, related_name="latent_findings"
    )
    severity = models.CharField(max_length=16, choices=Severity.choices)
    observation = models.TextField()
    detected_at = models.DateTimeField(auto_now_add=True, db_index=True)
    promoted_to = models.ForeignKey(
        Finding,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="promoted_from",
        help_text="Set if later brought into scope.",
    )
    dismissed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="dismissed_latent_findings",
    )
    dismissal_reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-detected_at"]
        unique_together = [("tenant", "canonical_control", "evidence")]
        indexes = [models.Index(fields=["tenant", "severity", "-detected_at"])]

    def __str__(self):
        return f"Latent {self.canonical_control.code} for {self.tenant}"

    @property
    def is_open(self) -> bool:
        return self.dismissed_by_id is None and self.promoted_to_id is None


class ScoreOverride(TimeStampedModel):
    """Every automated score can be overridden, with a reason. BUILD_PLAN §2.6.

    Collectors will be wrong, and a control may be satisfied by a compensating
    control no API can see. Reports show adjusted scores; the audit trail
    retains the machine original.
    """

    finding = models.ForeignKey(Finding, on_delete=models.CASCADE, related_name="overrides")
    old_score = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    new_score = models.DecimalField(max_digits=6, decimal_places=2)
    old_severity = models.CharField(max_length=16, blank=True)
    new_severity = models.CharField(max_length=16, choices=Severity.choices)
    reason = models.TextField(help_text="Mandatory. Appears in the audit trail.")
    overridden_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="score_overrides"
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.finding.control.code}: {self.old_severity} → {self.new_severity}"
