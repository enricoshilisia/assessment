"""Framework content. BUILD_PLAN §2.1, §5.4.

Controls, scoring rules, collector bindings and citations are database content
authored through the admin — adding Nigeria, or a new framework, is a content
operation, not a deployment.

There is no Question model. Removed entirely (§5.4).
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.core.models import EvidenceSource, Level, Severity, TimeStampedModel


class ScoringModel(models.TextChoices):
    """BUILD_PLAN §8."""

    WEIGHTED_PERCENTAGE = "weighted_percentage", "Weighted percentage (0–100)"
    MATURITY_5 = "maturity_5", "Maturity level 1–5"
    PASS_FAIL_BLOCKING = "pass_fail_blocking", "Pass/fail with blocking failures"
    COMPOSITE = "composite", "Composite — model varies per pillar"


class FrameworkStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"
    RETIRED = "retired", "Retired"


class Framework(TimeStampedModel):
    slug = models.SlugField(max_length=100)
    name = models.CharField(max_length=200)
    version = models.CharField(max_length=20, default="1.0")
    status = models.CharField(
        max_length=16, choices=FrameworkStatus.choices, default=FrameworkStatus.DRAFT
    )
    description = models.TextField(blank=True)
    # Printed in every report for this framework. The sovereignty framework
    # uses it for the Microsoft partnership disclosure (BUILD_PLAN §16): it is
    # content a partner can review and change, not prose buried in a template.
    report_disclosure = models.TextField(blank=True)
    scoring_model = models.CharField(
        max_length=32, choices=ScoringModel.choices, default=ScoringModel.WEIGHTED_PERCENTAGE
    )
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="published_frameworks",
    )

    class Meta:
        unique_together = [("slug", "version")]
        ordering = ["name", "-version"]

    def __str__(self):
        return f"{self.name} v{self.version}"

    @property
    def is_editable(self) -> bool:
        """Published versions are immutable (§2.1).

        Assessments record which version they ran against; editing a published
        framework would retroactively change what a delivered report meant.
        """
        return self.status == FrameworkStatus.DRAFT

    def clean(self):
        if self.pk:
            original = Framework.objects.filter(pk=self.pk).values("status").first()
            if (
                original
                and original["status"] == FrameworkStatus.PUBLISHED
                and self.status == FrameworkStatus.DRAFT
            ):
                raise ValidationError(
                    "A published framework cannot return to draft. Create a new version instead."
                )

    @property
    def control_count(self) -> int:
        return Control.objects.filter(pillar__framework=self).count()

    @property
    def unmapped_control_count(self) -> int:
        """Controls with no canonical mapping — they cannot roll up to the dashboard."""
        return (
            Control.objects.filter(pillar__framework=self, canonical_mappings__isnull=True)
            .distinct()
            .count()
        )


class Pillar(models.Model):
    framework = models.ForeignKey(Framework, on_delete=models.CASCADE, related_name="pillars")
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    weight = models.DecimalField(max_digits=5, decimal_places=2, default=1.00)
    # Only meaningful when the framework's scoring_model is "composite" (§8).
    scoring_model = models.CharField(
        max_length=32,
        choices=ScoringModel.choices,
        blank=True,
        help_text="Overrides the framework model. Used by composite frameworks only.",
    )
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["framework", "order", "code"]
        unique_together = [("framework", "code")]

    def __str__(self):
        return f"{self.code} — {self.name}"

    @property
    def effective_scoring_model(self) -> str:
        return self.scoring_model or self.framework.scoring_model


class Control(TimeStampedModel):
    pillar = models.ForeignKey(Pillar, on_delete=models.CASCADE, related_name="controls")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=300)
    intent = models.TextField(blank=True, help_text="What this control is trying to establish.")
    weight = models.DecimalField(max_digits=5, decimal_places=2, default=1.00)

    # How this control is answered (§5.4). Collectors know nothing about scoring;
    # scoring rules read the payload by key (§2.2).
    evidence_source = models.CharField(
        max_length=16, choices=EvidenceSource.choices, default=EvidenceSource.COLLECTOR
    )
    collector_key = models.CharField(
        max_length=100,
        blank=True,
        db_index=True,
        help_text='e.g. "azure.storage_replication"',
    )
    payload_path = models.CharField(
        max_length=200,
        blank=True,
        help_text='Dotted path into the payload, e.g. "cross_border_replicated"',
    )
    derivation = models.TextField(
        blank=True,
        help_text="Expression across several collector payloads. Used when source is 'derived'.",
    )
    assertion_prompt = models.TextField(
        blank=True, help_text="Shown to the consultant when source is 'assertion'."
    )

    remediation = models.TextField(blank=True)
    reference_url = models.URLField(blank=True)
    external_reference = models.CharField(
        max_length=200,
        blank=True,
        help_text='Equivalent check in a published tool, e.g. "Microsoft ZTA 21781".',
    )

    # Prioritisation beyond severity: a high-risk, low-cost, low-impact control
    # is a quick win, and that is the slide a sponsor acts on.
    user_impact = models.CharField(max_length=8, choices=Level.choices, blank=True)
    implementation_cost = models.CharField(max_length=8, choices=Level.choices, blank=True)

    # Licence gating. A tenant without Entra ID P2 does not fail a risk-policy
    # control; it cannot have one. Reported as not licensed, never scored.
    minimum_licence = models.CharField(
        max_length=100, blank=True, help_text='Shown in the report, e.g. "Microsoft Entra ID P2".'
    )
    licence_service_plans = models.CharField(
        max_length=300,
        blank=True,
        help_text=(
            "Comma-separated service plan names from /subscribedSkus; any one satisfies "
            'the requirement, e.g. "AAD_PREMIUM_P2".'
        ),
    )
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["pillar", "order", "code"]
        unique_together = [("pillar", "code")]
        indexes = [models.Index(fields=["collector_key"])]

    def __str__(self):
        return f"{self.code} — {self.name}"

    def clean(self):
        if self.evidence_source == EvidenceSource.COLLECTOR and not self.collector_key:
            raise ValidationError(
                {"collector_key": "A collector-sourced control must name a collector key."}
            )
        if self.evidence_source == EvidenceSource.DERIVED and not self.derivation:
            raise ValidationError(
                {"derivation": "A derived control must supply a derivation expression."}
            )
        if self.evidence_source == EvidenceSource.ASSERTION and not self.assertion_prompt:
            raise ValidationError(
                {
                    "assertion_prompt": "An assertion control must supply a prompt for the consultant."
                }
            )
        if self.licence_service_plans and not self.minimum_licence:
            raise ValidationError(
                {"minimum_licence": "Name the licence so the report can say what is missing."}
            )

    @property
    def service_plans(self) -> list[str]:
        return [p.strip() for p in self.licence_service_plans.split(",") if p.strip()]

    @property
    def canonical_control(self):
        """The primary canonical control this maps to, preferring an exact match."""
        mapping = (
            self.canonical_mappings.select_related("canonical")
            .order_by("confidence", "pk")  # exact first; then the mapping listed first
            .first()
        )
        return mapping.canonical if mapping else None


class ScoringRule(models.Model):
    """Rules evaluate in order; first match wins (§5.4).

    ``expression`` runs in a sandboxed restricted evaluator (simpleeval with a
    whitelist), never eval(). Framework authors are trusted staff, but the
    sandbox stops an authoring mistake becoming remote code execution.
    """

    control = models.ForeignKey(Control, on_delete=models.CASCADE, related_name="scoring_rules")
    expression = models.TextField(
        help_text='Sandboxed expression over the payload, e.g. "cross_border_replicated > 0"'
    )
    score = models.DecimalField(max_digits=6, decimal_places=2)
    severity = models.CharField(max_length=16, choices=Severity.choices)
    finding_text = models.TextField(
        help_text='Templated, e.g. "Only {coverage_pct}% of users enrolled in MFA"'
    )
    recommendation = models.TextField(blank=True)
    # Blank means the score decides pass or fail. "investigate" marks a state the
    # API can show but not judge — risk detections awaiting triage, say — so the
    # finding is reported for a consultant to assess and excluded from the score.
    outcome = models.CharField(
        max_length=16,
        blank=True,
        choices=[("investigate", "Investigate")],
    )
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["control", "order"]

    def __str__(self):
        return f"{self.control.code} #{self.order}: {self.expression[:50]}"
