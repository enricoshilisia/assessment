"""AI narrative generation records. BUILD_PLAN §11."""

from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel


class PromptTemplate(TimeStampedModel):
    """Versioned database records, editable by Practice Leads (§9 Phase 7)."""

    TARGETS = [
        ("executive_summary", "Executive summary"),
        ("finding_narrative", "Per-finding narrative"),
        ("roadmap_prose", "Roadmap prose"),
        ("jurisdiction_commentary", "Jurisdiction commentary"),
        ("conclusion", "Conclusion"),
        ("scope_note", "Scope note"),
    ]

    target = models.CharField(max_length=40, choices=TARGETS)
    version = models.PositiveIntegerField(default=1)
    system_prompt = models.TextField(
        help_text="Must state that every factual claim traces to supplied data."
    )
    user_prompt = models.TextField(help_text="Jinja-style placeholders over the finding set.")
    max_tokens = models.PositiveIntegerField(default=1200)
    is_active = models.BooleanField(default=True)
    edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="edited_prompts",
    )

    class Meta:
        ordering = ["target", "-version"]
        unique_together = [("target", "version")]

    def __str__(self):
        return f"{self.get_target_display()} v{self.version}"


class NarrativeBlock(TimeStampedModel):
    """One generated block, with the evidence needed to defend it.

    Human review is mandatory before approval — enforced by workflow state, not
    policy (§11 point 5).
    """

    report = models.ForeignKey(
        "reporting.Report", on_delete=models.CASCADE, related_name="narrative_blocks"
    )
    target = models.CharField(max_length=40)
    content = models.TextField()
    provider = models.CharField(max_length=40, help_text="Which provider generated this block.")
    model_name = models.CharField(max_length=80, blank=True)
    prompt_template = models.ForeignKey(
        PromptTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="blocks",
    )
    input_context = models.JSONField(default=dict, blank=True)

    # BUILD_PLAN §11 point 4: a post-generation check flags any number in the
    # output not present in the input context. The failure mode for AI-generated
    # consulting reports is confident, plausible, wrong figures.
    unverified_numbers = models.JSONField(default=list, blank=True)

    prompt_tokens = models.PositiveIntegerField(default=0)
    completion_tokens = models.PositiveIntegerField(default=0)

    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_narrative_blocks",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    edited_content = models.TextField(blank=True, help_text="Consultant's edit, if any.")

    class Meta:
        ordering = ["report", "target"]

    def __str__(self):
        return f"{self.target} for {self.report.reference}"

    @property
    def final_content(self) -> str:
        return self.edited_content or self.content

    @property
    def is_reviewed(self) -> bool:
        return self.reviewed_by_id is not None

    @property
    def has_unverified_numbers(self) -> bool:
        return bool(self.unverified_numbers)
