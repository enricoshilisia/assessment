"""Materialised portfolio aggregates. BUILD_PLAN §12.

"Do not compute live past ~50 customers." Snapshots are refreshed by nightly
Celery beat plus on demand after any assessment completes.
"""

from django.db import models

from apps.core.models import TimeStampedModel


class PortfolioSnapshot(TimeStampedModel):
    """One canonical control's prevalence across the assessed portfolio."""

    canonical_control = models.ForeignKey(
        "taxonomy.CanonicalControl", on_delete=models.CASCADE, related_name="snapshots"
    )
    # Segment dimensions. Null means "across the whole portfolio"; a value means
    # this row is the peer-group figure for that segment (§9b benchmark card).
    country = models.ForeignKey(
        "jurisdictions.Country", on_delete=models.CASCADE, null=True, blank=True
    )
    industry = models.ForeignKey(
        "customers.Industry", on_delete=models.CASCADE, null=True, blank=True
    )
    size_band = models.CharField(max_length=16, blank=True)

    assessed_customers = models.PositiveIntegerField(default=0)
    failing_customers = models.PositiveIntegerField(default=0)
    critical_count = models.PositiveIntegerField(default=0)
    high_count = models.PositiveIntegerField(default=0)
    mean_score = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    computed_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        ordering = ["-failing_customers"]
        unique_together = [("canonical_control", "country", "industry", "size_band")]
        indexes = [models.Index(fields=["canonical_control", "-computed_at"])]

    def __str__(self):
        return f"{self.canonical_control.code}: {self.failing_customers}/{self.assessed_customers}"

    @property
    def prevalence_pct(self) -> float:
        if not self.assessed_customers:
            return 0.0
        return round(self.failing_customers / self.assessed_customers * 100, 1)

    @property
    def is_publishable(self) -> bool:
        """Never display a benchmark computed on fewer than five customers (§12).

        A benchmark of one is a breach of confidence dressed as insight.
        """
        from django.conf import settings

        return self.assessed_customers >= settings.BENCHMARK_MIN_SAMPLE
