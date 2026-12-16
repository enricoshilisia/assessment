"""Licence position and workload usage.

Deliberately separate from findings and scoring. A security finding and a
renewal recommendation are different assertions with different consequences: one
says a tenant is exposed, the other says a customer is overspending. Routing
"140 dormant E3 seats" through the scoring engine would let a commercial
observation move a compliance score, and a bank's internal audit function would
be right to ask why its sovereignty rating moved when nothing about sovereignty
changed.

What is shared is provenance. Every figure here traces to a collector result at
a known timestamp against a known tenant, exactly as §1.3 requires, and where
Graph and the Exchange sidecar disagree the model records both rather than
silently preferring one.
"""

from __future__ import annotations

from datetime import date

from django.db import models

from apps.core.models import TimeStampedModel


class ReclaimCategory(models.TextChoices):
    """Why a seat is a candidate, ordered by how safe it is to act on."""

    DISABLED = "disabled", "Account disabled — reclaim immediately"
    NEVER_ACTIVE = "never_active", "Licensed, no activity in window"
    DORMANT = "dormant", "No sign-in beyond threshold"
    DUPLICATE = "duplicate", "Overlapping SKUs on one user"
    OVERSIZED = "oversized", "Paying for a tier the usage does not need"
    GUEST = "guest", "Guest account holding a paid seat"
    NONE = "none", "Active — no action"


class BlockReason(models.TextChoices):
    """Why an otherwise-dormant seat must not be reclaimed.

    Existing separately from the category because these override it. A mailbox
    under litigation hold is dormant *and* untouchable, and a reclaim list that
    loses the second half creates a legal problem out of a cost saving.
    """

    NONE = "", "Not blocked"
    LITIGATION_HOLD = "litigation_hold", "Mailbox under litigation hold"
    IN_PLACE_HOLD = "in_place_hold", "Mailbox under in-place hold"
    SHARED_MAILBOX = "shared_mailbox", "Shared mailbox — licence may be required for size"
    GROUP_ASSIGNED = "group_assigned", "Licence inherited from a group"
    RECENTLY_CREATED = "recently_created", "Account created inside the window"
    SERVICE_ACCOUNT = "service_account", "Appears to be a service account"


class UsageRun(TimeStampedModel):
    """One usage collection against one tenant.

    Separate from CollectionRun rather than a flag on it: usage is collected on
    a different cadence (monthly, near renewal) from a security assessment, and
    a usage run must be repeatable without re-running the whole security suite.
    """

    tenant = models.ForeignKey(
        "customers.CustomerTenant", on_delete=models.CASCADE, related_name="usage_runs"
    )
    collection_run = models.ForeignKey(
        "collectors.CollectionRun",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="usage_runs",
        help_text="The collection this was derived from, for provenance.",
    )
    period = models.CharField(
        max_length=8,
        default="D30",
        help_text="Reporting window of the Graph usage reports, e.g. D30.",
    )
    collected_at = models.DateTimeField(db_index=True)

    #: Snapshot of tenant-wide figures, so a historical run stays readable even
    #: after the per-user rows are pruned.
    total_users = models.PositiveIntegerField(default=0)
    licensed_users = models.PositiveIntegerField(default=0)
    active_users = models.PositiveIntegerField(default=0)
    reclaimable_seats = models.PositiveIntegerField(default=0)
    estimated_annual_saving = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    currency = models.CharField(max_length=3, default="USD")

    #: §1.3 and rule 3: what could not be read, and why.
    names_concealed = models.BooleanField(
        default=False,
        help_text="Tenant conceals usernames in usage reports — per-user attribution impossible.",
    )
    sign_in_data_available = models.BooleanField(default=True)
    coverage_notes = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-collected_at"]
        indexes = [models.Index(fields=["tenant", "-collected_at"])]

    def __str__(self):
        return f"{self.tenant} usage @ {self.collected_at:%Y-%m-%d}"

    @property
    def utilisation_pct(self) -> float:
        if not self.licensed_users:
            return 0.0
        return round(self.active_users / self.licensed_users * 100, 1)

    @property
    def is_attributable(self) -> bool:
        """Whether per-user rows can be tied to named people.

        False makes the per-user sheet meaningless, and the report must say so
        rather than presenting opaque tokens as though they were staff.
        """
        return not self.names_concealed


class UserUsage(TimeStampedModel):
    """One person's licence position and activity for one run."""

    run = models.ForeignKey(UsageRun, on_delete=models.CASCADE, related_name="users")

    upn = models.CharField(max_length=320, db_index=True)
    display_name = models.CharField(max_length=256, blank=True)
    department = models.CharField(max_length=128, blank=True)
    job_title = models.CharField(max_length=128, blank=True)
    account_enabled = models.BooleanField(null=True)
    user_type = models.CharField(max_length=32, blank=True)
    created_at_source = models.DateTimeField(null=True, blank=True)

    # -- licensing ----------------------------------------------------------
    sku_names = models.JSONField(default=list, blank=True)
    licence_count = models.PositiveSmallIntegerField(default=0)
    group_assigned = models.BooleanField(default=False)

    # -- activity -----------------------------------------------------------
    last_sign_in = models.DateTimeField(null=True, blank=True)
    last_activity_exchange = models.DateField(null=True, blank=True)
    last_activity_teams = models.DateField(null=True, blank=True)
    last_activity_onedrive = models.DateField(null=True, blank=True)
    last_activity_sharepoint = models.DateField(null=True, blank=True)

    email_send_count = models.PositiveIntegerField(default=0)
    email_receive_count = models.PositiveIntegerField(default=0)
    email_read_count = models.PositiveIntegerField(default=0)
    teams_message_count = models.PositiveIntegerField(default=0)
    teams_meeting_count = models.PositiveIntegerField(default=0)
    onedrive_file_count = models.PositiveIntegerField(default=0)

    # -- mailbox ------------------------------------------------------------
    mailbox_type = models.CharField(max_length=32, blank=True)
    mailbox_size_bytes = models.BigIntegerField(null=True, blank=True)
    mailbox_quota_bytes = models.BigIntegerField(null=True, blank=True)
    mailbox_item_count = models.BigIntegerField(null=True, blank=True)
    archive_size_bytes = models.BigIntegerField(null=True, blank=True)
    archive_status = models.CharField(max_length=32, blank=True)
    litigation_hold = models.BooleanField(default=False)
    in_place_hold = models.BooleanField(default=False)
    retention_policy = models.CharField(max_length=128, blank=True)

    # -- derived ------------------------------------------------------------
    days_inactive = models.IntegerField(
        null=True, blank=True, help_text="Null means no activity signal at all, not zero."
    )
    reclaim_category = models.CharField(
        max_length=20, choices=ReclaimCategory.choices, default=ReclaimCategory.NONE, db_index=True
    )
    block_reason = models.CharField(
        max_length=20, choices=BlockReason.choices, blank=True, default=BlockReason.NONE
    )
    #: Which collector each contested field came from. Rule 2: provenance is
    #: never lost, and Graph/sidecar disagreements are visible rather than
    #: resolved silently.
    sources = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-days_inactive", "upn"]
        unique_together = [("run", "upn")]
        indexes = [
            models.Index(fields=["run", "reclaim_category"]),
            models.Index(fields=["run", "-days_inactive"]),
        ]

    def __str__(self):
        return f"{self.upn} ({self.get_reclaim_category_display()})"

    @property
    def is_reclaimable(self) -> bool:
        """A candidate only when nothing blocks it. Both halves are required."""
        return (
            self.reclaim_category != ReclaimCategory.NONE
            and self.block_reason in ("", BlockReason.NONE)
        )

    @property
    def mailbox_usage_pct(self) -> float | None:
        if not self.mailbox_quota_bytes or self.mailbox_size_bytes is None:
            return None
        return round(self.mailbox_size_bytes / self.mailbox_quota_bytes * 100, 1)

    @property
    def total_activity(self) -> int:
        return (
            self.email_send_count
            + self.teams_message_count
            + self.teams_meeting_count
            + self.onedrive_file_count
        )


class SkuPosition(TimeStampedModel):
    """Owned versus assigned versus actually used, per SKU.

    The three numbers a renewal turns on. Owned comes from /subscribedSkus,
    assigned from per-user assignment, used from the activity reports — three
    collectors, and the gap between the second and third is the conversation.
    """

    run = models.ForeignKey(UsageRun, on_delete=models.CASCADE, related_name="skus")

    sku_id = models.CharField(max_length=64)
    sku_part_number = models.CharField(max_length=128, db_index=True)
    display_name = models.CharField(max_length=200, blank=True)

    purchased = models.PositiveIntegerField(default=0)
    assigned = models.PositiveIntegerField(default=0)
    active = models.PositiveIntegerField(default=0)
    reclaimable = models.PositiveIntegerField(default=0)

    #: Unit price is entered by a consultant from the customer's agreement, not
    #: read from an API — Microsoft exposes no per-tenant price. Null until
    #: someone enters it, and the report says "not priced" rather than guessing.
    unit_price_monthly = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True
    )
    currency = models.CharField(max_length=3, default="USD")
    priced_by = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="priced_skus",
    )
    renewal_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-reclaimable", "sku_part_number"]
        unique_together = [("run", "sku_id")]

    def __str__(self):
        return f"{self.sku_part_number}: {self.assigned}/{self.purchased}"

    @property
    def unassigned(self) -> int:
        """Bought and sitting on the shelf — reclaimable with nobody to consult."""
        return max(self.purchased - self.assigned, 0)

    @property
    def utilisation_pct(self) -> float | None:
        if not self.assigned:
            return None
        return round(self.active / self.assigned * 100, 1)

    @property
    def annual_saving(self):
        """Null when unpriced — never zero, which would read as 'no saving'."""
        if self.unit_price_monthly is None:
            return None
        return (self.reclaimable + self.unassigned) * self.unit_price_monthly * 12

    @property
    def days_to_renewal(self) -> int | None:
        if not self.renewal_date:
            return None
        return (self.renewal_date - date.today()).days
