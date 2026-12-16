"""Report templates, generation and delivery. BUILD_PLAN §5.10, §2.5."""

import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStampedModel


class TemplateKind(models.TextChoices):
    ASSESSMENT = "assessment", "Single assessment"
    COMBINED = "combined", "Combined engagement"
    EXECUTIVE = "executive", "Executive summary"
    PORTFOLIO = "portfolio", "Portfolio review"
    # Licence and usage optimisation, not an assessment: it carries no scores,
    # no severities and no findings (see apps/usage).
    USAGE = "usage", "Usage and licence review"


class ReportStatus(models.TextChoices):
    GENERATING = "generating", "Generating"
    DRAFT = "draft", "Draft"
    IN_REVIEW = "in_review", "In review"
    APPROVED = "approved", "Approved"
    ISSUED = "issued", "Issued"
    SUPERSEDED = "superseded", "Superseded"


class ReportTemplate(TimeStampedModel):
    """A CPS-supplied .docx consumed directly by docxtpl (§10)."""

    name = models.CharField(max_length=200)
    kind = models.CharField(
        max_length=16, choices=TemplateKind.choices, default=TemplateKind.ASSESSMENT
    )
    docx_file = models.FileField(upload_to="report_templates/")
    placeholder_map = models.JSONField(
        default=dict,
        blank=True,
        help_text="Variables found at upload, and any warnings raised.",
    )
    is_default = models.BooleanField(default=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="uploaded_templates"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["kind", "name", "-version"]

    def __str__(self):
        return f"{self.name} v{self.version}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_default:
            ReportTemplate.objects.filter(kind=self.kind).exclude(pk=self.pk).update(
                is_default=False
            )


class Report(TimeStampedModel):
    engagement = models.ForeignKey(
        "engagements.Engagement", on_delete=models.CASCADE, related_name="reports"
    )
    assessments = models.ManyToManyField("engagements.Assessment", related_name="reports")
    template = models.ForeignKey(ReportTemplate, on_delete=models.PROTECT, related_name="reports")
    reference = models.CharField(max_length=40, unique=True)  # "CPS-2026-0142-R2"
    version = models.PositiveIntegerField(default=1)
    status = models.CharField(
        max_length=16, choices=ReportStatus.choices, default=ReportStatus.GENERATING
    )

    # BUILD_PLAN §2.5: an issued report captures rendered content, framework
    # version, scoring and branding. A later framework revision must never
    # retroactively change a document already sent.
    snapshot = models.JSONField(default=dict, blank=True)

    docx_file = models.FileField(upload_to="generated/", null=True, blank=True)
    pdf_file = models.FileField(upload_to="generated/", null=True, blank=True)

    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="generated_reports"
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_reports",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    issued_at = models.DateTimeField(null=True, blank=True)
    generation_error = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reference} ({self.get_status_display()})"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = f"{self.engagement.reference}-R{self.version}"
        super().save(*args, **kwargs)

    @property
    def is_generating(self) -> bool:
        return self.status == ReportStatus.GENERATING

    @property
    def unreviewed_ai_findings(self):
        """A report cannot reach 'approved' with unreviewed AI blocks (§11)."""
        from apps.findings.models import Finding

        return Finding.objects.filter(
            assessment__in=self.assessments.all(),
            ai_reviewed_by__isnull=True,
        ).exclude(ai_narrative="")

    @property
    def can_be_approved(self) -> bool:
        return self.status == ReportStatus.IN_REVIEW and not self.unreviewed_ai_findings.exists()

    def issue(self, user) -> None:
        self.status = ReportStatus.ISSUED
        self.issued_at = timezone.now()
        self.save(update_fields=["status", "issued_at", "updated_at"])
        # Regenerating produces a new version with its own reference (§2.5);
        # earlier versions become superseded rather than being replaced.
        Report.objects.filter(engagement=self.engagement, status=ReportStatus.ISSUED).exclude(
            pk=self.pk
        ).update(status=ReportStatus.SUPERSEDED)


class ReportShare(TimeStampedModel):
    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="shares")
    token = models.CharField(max_length=64, unique=True, db_index=True)
    recipient_email = models.EmailField()
    expires_at = models.DateTimeField()
    password_hash = models.CharField(max_length=128, blank=True)
    max_downloads = models.PositiveSmallIntegerField(null=True, blank=True)
    download_count = models.PositiveSmallIntegerField(default=0)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_shares"
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.report.reference} → {self.recipient_email}"

    def save(self, *args, **kwargs):
        if not self.token:
            self.token = secrets.token_urlsafe(32)
        super().save(*args, **kwargs)

    @property
    def is_valid(self) -> bool:
        if self.revoked_at or timezone.now() >= self.expires_at:
            return False
        return self.max_downloads is None or self.download_count < self.max_downloads


class ShareAccessLog(models.Model):
    share = models.ForeignKey(ReportShare, on_delete=models.CASCADE, related_name="accesses")
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    action = models.CharField(
        max_length=10, choices=[("view", "Viewed"), ("download", "Downloaded")]
    )
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at"]

    def __str__(self):
        return f"{self.action} {self.share.report.reference} at {self.at:%Y-%m-%d %H:%M}"
