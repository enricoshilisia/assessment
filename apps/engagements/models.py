"""Engagement lifecycle. BUILD_PLAN §5.7."""

from django.conf import settings
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone

from apps.core.models import TimeStampedModel


class EngagementStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    CONNECTING = "connecting", "Connecting"
    COLLECTING = "collecting", "Collecting"
    ANALYSIS = "analysis", "Analysis"
    REVIEW = "review", "Internal review"
    DELIVERED = "delivered", "Delivered"
    ARCHIVED = "archived", "Archived"


class AssessmentStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    SCORING = "scoring", "Scoring"
    COMPLETED = "completed", "Completed"
    FAILED = "failed", "Failed"


class Engagement(TimeStampedModel):
    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.PROTECT, related_name="engagements"
    )
    reference = models.CharField(max_length=30, unique=True, db_index=True)  # "CPS-2026-0142"
    title = models.CharField(max_length=250)
    # Drives the regulatory overlay. Defaults from the customer but is set per
    # engagement, because a group may run an engagement for a branch in another
    # country.
    country = models.ForeignKey(
        "jurisdictions.Country", on_delete=models.PROTECT, related_name="engagements"
    )
    status = models.CharField(
        max_length=16, choices=EngagementStatus.choices, default=EngagementStatus.DRAFT
    )
    lead = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="led_engagements"
    )
    team = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="engagements")
    started_on = models.DateField(null=True, blank=True)
    delivered_on = models.DateField(null=True, blank=True)
    scope_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "-created_at"]),
            models.Index(fields=["customer", "status"]),
        ]

    def __str__(self):
        return f"{self.reference} — {self.title}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = self.next_reference()
        super().save(*args, **kwargs)

    @classmethod
    def next_reference(cls) -> str:
        """Allocate the next CPS-YYYY-NNNN reference.

        Wrapped in a transaction with a row lock at call sites that create in
        bulk; for interactive creation the unique constraint on ``reference`` is
        the real guarantee and a collision simply retries.
        """
        year = timezone.now().year
        prefix = f"CPS-{year}-"
        with transaction.atomic():
            last = (
                cls.objects.select_for_update()
                .filter(reference__startswith=prefix)
                .order_by("-reference")
                .values_list("reference", flat=True)
                .first()
            )
            sequence = int(last.rsplit("-", 1)[1]) + 1 if last else 1
        return f"{prefix}{sequence:04d}"

    def get_absolute_url(self):
        return reverse("engagements:detail", args=[self.pk])

    def can_be_edited_by(self, user) -> bool:
        if user.can("edit_any_engagement"):
            return True
        return self.lead_id == user.pk or self.team.filter(pk=user.pk).exists()

    @property
    def tenants(self):
        """Distinct tenants across this engagement's assessments."""
        from apps.customers.models import CustomerTenant

        return CustomerTenant.objects.filter(
            pk__in=self.assessments.values_list("tenant_id", flat=True)
        ).distinct()


class Assessment(TimeStampedModel):
    """One framework applied within one engagement.

    Selecting "Copilot Readiness + Digital Sovereignty" creates two rows sharing
    one engagement, one tenant, one country overlay — and, critically, one
    collection run (§2.4, §5.7).
    """

    engagement = models.ForeignKey(Engagement, on_delete=models.CASCADE, related_name="assessments")
    framework = models.ForeignKey(
        "catalog.Framework",
        on_delete=models.PROTECT,
        related_name="assessments",
        help_text="Pinned version. A later framework revision never changes this assessment.",
    )
    tenant = models.ForeignKey(
        "customers.CustomerTenant", on_delete=models.PROTECT, related_name="assessments"
    )
    status = models.CharField(
        max_length=16, choices=AssessmentStatus.choices, default=AssessmentStatus.PENDING
    )
    # Empty means every pillar in the framework.
    scope_pillars = models.ManyToManyField("catalog.Pillar", blank=True)
    collection_run = models.ForeignKey(
        "collectors.CollectionRun",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assessments",
    )
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    overall_score = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    maturity_level = models.CharField(max_length=40, blank=True)
    verdict = models.CharField(
        max_length=40,
        blank=True,
        help_text='e.g. "Ready", "Not ready" — set by the scoring engine.',
    )

    class Meta:
        ordering = ["engagement", "framework__name"]
        unique_together = [("engagement", "framework", "tenant")]
        indexes = [
            # Powers the §12 dashboard aggregate; called out there explicitly.
            models.Index(fields=["status", "completed_at"]),
        ]

    def __str__(self):
        return f"{self.engagement.reference}: {self.framework}"

    @property
    def pillars_in_scope(self):
        """Scoped pillars, or every pillar when no scope was set."""
        scoped = self.scope_pillars.all()
        return scoped if scoped.exists() else self.framework.pillars.all()
