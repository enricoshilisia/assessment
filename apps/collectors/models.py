"""Collection runs and their results. BUILD_PLAN §5.8, §7.1."""

from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStampedModel


class RunStatus(models.TextChoices):
    QUEUED = "queued", "Queued"
    RUNNING = "running", "Running"
    PARTIAL = "partial", "Partial success"
    COMPLETE = "complete", "Complete"
    FAILED = "failed", "Failed"
    PAUSED = "paused", "Paused"
    STOPPED = "stopped", "Stopped"


#: A run in one of these states is still being worked, and its page polls.
LIVE_STATUSES = {RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.PAUSED}


class RunControl(models.TextChoices):
    """What a consultant has asked a live run to do.

    Requests, not commands: the runner honours them between collectors. An API
    call or a PowerShell session already in flight is never cut off mid-way,
    because a half-finished read is worse than a late stop.
    """

    NONE = "", "None"
    PAUSE = "pause", "Pause requested"
    STOP = "stop", "Stop requested"


class ResultStatus(models.TextChoices):
    OK = "ok", "OK"
    SKIPPED = "skipped", "Skipped"
    UNAUTHORISED = "unauthorised", "Unauthorised"
    THROTTLED = "throttled", "Throttled"
    ERROR = "error", "Error"


class CollectionRun(TimeStampedModel):
    """One collection against one tenant.

    Framework-agnostic by design (§2.4): a run gathers everything the platform
    knows how to read, not just what the current framework needs. Collect once,
    score many times — this is the mechanism behind latent findings (§9c).
    """

    tenant = models.ForeignKey(
        "customers.CustomerTenant", on_delete=models.CASCADE, related_name="runs"
    )
    consent = models.ForeignKey(
        "connections.TenantConsent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="runs",
    )
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="triggered_runs"
    )
    status = models.CharField(max_length=16, choices=RunStatus.choices, default=RunStatus.QUEUED)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    scope = models.JSONField(default=dict, blank=True, help_text="Collector groups requested.")
    summary = models.JSONField(default=dict, blank=True, help_text="Counts per service.")
    celery_task_id = models.CharField(max_length=64, blank=True)
    control = models.CharField(max_length=8, choices=RunControl.choices, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["tenant", "-created_at"]), models.Index(fields=["status"])]

    def __str__(self):
        return f"Run {self.pk} — {self.tenant} ({self.status})"

    @property
    def is_live(self) -> bool:
        return self.status in LIVE_STATUSES

    @property
    def is_orphaned(self) -> bool:
        """Live on paper, but nothing has touched it for a long time.

        Without a broker a run lives inside the web server, so a restart kills
        it silently. The runner heartbeats between collectors; ten quiet
        minutes is far longer than any single collector takes.
        """
        return self.is_live and timezone.now() - self.updated_at > timedelta(minutes=10)

    @property
    def duration_seconds(self) -> float | None:
        if not self.started_at:
            return None
        end = self.finished_at or timezone.now()
        return (end - self.started_at).total_seconds()

    @property
    def progress(self) -> dict:
        """Drives the HTMX live progress panel (§9 Phase 2)."""
        counts = dict(
            self.results.values_list("status")
            .annotate(n=models.Count("status"))
            .values_list("status", "n")
        )
        done = sum(counts.values())
        expected = self.summary.get("expected_collectors") or done
        return {
            "done": done,
            "expected": expected,
            "percent": int(done / expected * 100) if expected else 0,
            "by_status": counts,
        }

    def finalise(self) -> None:
        """Set the terminal status from the results.

        A run is COMPLETE only if nothing errored or was refused. Anything less
        is PARTIAL, and the report must state which sections were not assessed
        (§13.6: never a silent gap).
        """
        statuses = set(self.results.values_list("status", flat=True))
        if self.control == RunControl.STOP:
            # Stopped by a person: what was collected is kept and used, and the
            # collectors never started are recorded as skipped, so the report
            # still says exactly which sections were not assessed.
            self.status = RunStatus.STOPPED
        elif not statuses:
            self.status = RunStatus.FAILED
        elif statuses <= {ResultStatus.OK}:
            self.status = RunStatus.COMPLETE
        elif ResultStatus.OK in statuses:
            self.status = RunStatus.PARTIAL
        else:
            self.status = RunStatus.FAILED
        self.finished_at = timezone.now()
        self.save(update_fields=["status", "finished_at", "updated_at"])


class CollectorResult(models.Model):
    run = models.ForeignKey(CollectionRun, on_delete=models.CASCADE, related_name="results")
    collector_key = models.CharField(max_length=100, db_index=True)
    service = models.CharField(max_length=60)
    auth_tier = models.CharField(max_length=1, blank=True)
    status = models.CharField(max_length=16, choices=ResultStatus.choices)
    payload = models.JSONField(null=True, blank=True)
    # Purged after RAW_PAYLOAD_RETENTION_DAYS (§7). The derived payload above is
    # what scoring reads, so purging raw responses costs nothing analytically.
    raw_response = models.JSONField(null=True, blank=True)
    error_detail = models.TextField(blank=True)
    # Recorded so the report can cite the exact endpoint behind every finding (§1.3).
    endpoint = models.CharField(max_length=300, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    collected_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["collector_key"]
        unique_together = [("run", "collector_key")]
        indexes = [models.Index(fields=["collector_key", "-collected_at"])]

    def __str__(self):
        return f"{self.collector_key} ({self.status})"

    @property
    def succeeded(self) -> bool:
        return self.status == ResultStatus.OK


class DataQualityFlag(TimeStampedModel):
    """Raised when two endpoints disagree. BUILD_PLAN §5.8.

    Handles the "0 / 10 / 200 SharePoint sites" problem directly: when sources
    conflict the platform flags it rather than silently choosing one. The report
    surfaces these in a verification annex. This is a feature, not an apology.
    """

    run = models.ForeignKey(CollectionRun, on_delete=models.CASCADE, related_name="quality_flags")
    description = models.TextField()
    values = models.JSONField(default=dict, help_text="The conflicting values and their sources.")
    severity = models.CharField(
        max_length=10, choices=[("info", "Info"), ("warning", "Warning")], default="warning"
    )
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_quality_flags",
    )
    resolution = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.description[:80]

    @property
    def is_resolved(self) -> bool:
        return self.resolved_by_id is not None


class LandingZonePattern(TimeStampedModel):
    """Output of the four-stage ALZ detector. BUILD_PLAN §7.1.

    Critical scoring principle recorded here because it is easy to lose: "not
    ALZ" is not "bad". The framework assesses conformance to the pattern
    DETECTED, not conformance to Microsoft's template.
    """

    PATTERNS = [
        ("alz", "Azure Landing Zone"),
        ("alz_partial", "ALZ-derived, significant drift"),
        ("custom_structured", "Custom, structured"),
        ("flat", "Flat / no management group design"),
        ("unknown", "Indeterminate"),
    ]

    run = models.ForeignKey(CollectionRun, on_delete=models.CASCADE, related_name="lz_patterns")
    pattern = models.CharField(max_length=24, choices=PATTERNS, default="unknown")
    confidence = models.DecimalField(max_digits=3, decimal_places=2, default=0)  # 0–1
    detected_version = models.CharField(max_length=40, blank=True)
    topology = models.CharField(max_length=20, blank=True)  # hub_spoke, vwan, flat
    deployment_method = models.CharField(max_length=20, blank=True)  # terraform, bicep, portal
    mg_depth = models.PositiveSmallIntegerField(null=True, blank=True)
    drift_summary = models.JSONField(default=dict, blank=True)
    evidence = models.JSONField(
        default=dict, blank=True, help_text="Per-stage scores and reasoning."
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_pattern_display()} ({self.confidence:.0%} confidence)"
