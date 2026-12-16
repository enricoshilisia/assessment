"""Customers, their tenants and their Azure estate. BUILD_PLAN §5.2."""

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.urls import reverse
from django.utils.text import slugify

from apps.core.models import SizeBand, TimeStampedModel

#: Azure and Entra identifiers are GUIDs. Validating here stops a mistyped
#: tenant ID becoming an AADSTS700016 three weeks later, and is the model-level
#: half of the wrong-tenant protection described in ASSESSMENT_RUNBOOK §2.
GUID_VALIDATOR = RegexValidator(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$",
    message="Must be a GUID, e.g. 3f2504e0-4f89-11d3-9a0c-0305e82c3301.",
)


class Industry(models.Model):
    name = models.CharField(max_length=120, unique=True)
    slug = models.SlugField(unique=True)
    # Benchmarks are segmented by industry (§9b); a stable code keeps the
    # peer-group definition from drifting when someone renames the label.
    # Unique because two rows sharing a code would silently merge peer groups.
    code = models.CharField(max_length=16, unique=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "industries"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)


class Customer(TimeStampedModel):
    name = models.CharField(max_length=200)
    slug = models.SlugField(unique=True, max_length=220)
    legal_name = models.CharField(max_length=250, blank=True)
    country = models.ForeignKey(
        "jurisdictions.Country", on_delete=models.PROTECT, related_name="customers"
    )
    industry = models.ForeignKey(
        Industry, on_delete=models.PROTECT, null=True, blank=True, related_name="customers"
    )
    size_band = models.CharField(max_length=16, choices=SizeBand.choices, blank=True)

    logo = models.ImageField(upload_to="customer_logos/", blank=True, null=True)
    primary_colour = models.CharField(
        max_length=7, blank=True, help_text="Hex, e.g. #0F62FE. Used in generated charts."
    )

    account_manager = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="managed_customers",
    )

    # The Kenchic multi-branch case (§5.2): branches roll up to a group and the
    # dashboard can present either level.
    is_group = models.BooleanField(default=False)
    parent = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="branches"
    )

    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["country", "industry", "size_band"])]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)[:220]
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("customers:detail", kwargs={"slug": self.slug})

    @property
    def group_root(self) -> "Customer":
        """Walk to the top of the branch tree, defensively bounded against cycles."""
        node, seen = self, {self.pk}
        while node.parent_id and node.parent_id not in seen:
            node = node.parent
            seen.add(node.pk)
        return node

    def all_tenants(self):
        """Tenants for this customer and, for a group, all of its branches."""
        from django.db.models import Q

        return CustomerTenant.objects.filter(
            Q(customer=self) | Q(customer__parent=self)
        ).select_related("customer")


class CustomerContact(TimeStampedModel):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="contacts")
    full_name = models.CharField(max_length=200)
    email = models.EmailField()
    job_title = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    is_primary = models.BooleanField(default=False)
    receives_reports = models.BooleanField(default=True)

    class Meta:
        ordering = ["-is_primary", "full_name"]
        unique_together = [("customer", "email")]

    def __str__(self):
        return f"{self.full_name} ({self.customer.name})"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # Exactly one primary contact per customer.
        if self.is_primary:
            CustomerContact.objects.filter(customer=self.customer).exclude(pk=self.pk).update(
                is_primary=False
            )


class CustomerTenant(TimeStampedModel):
    """One Microsoft 365 / Entra tenant belonging to a customer."""

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="tenants")
    label = models.CharField(max_length=150, help_text='e.g. "Head office", "Nakuru branch"')
    tenant_id = models.CharField(max_length=36, validators=[GUID_VALIDATOR], db_index=True)
    # Optional at creation: a directory ID alone identifies the tenant, and not
    # every customer has a custom domain to hand. The Tier B sidecar does need
    # it (it passes -Organization), so `graph.domains` backfills it on the first
    # successful collection.
    primary_domain = models.CharField(max_length=253, blank=True)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-is_default", "label"]
        unique_together = [("customer", "tenant_id")]

    def __str__(self):
        return f"{self.customer.name} — {self.label}"

    def save(self, *args, **kwargs):
        self.tenant_id = self.tenant_id.lower().strip()
        super().save(*args, **kwargs)
        if self.is_default:
            CustomerTenant.objects.filter(customer=self.customer).exclude(pk=self.pk).update(
                is_default=False
            )

    def get_absolute_url(self):
        return reverse("connections:tenant_detail", args=[self.pk])

    @property
    def active_consent(self):
        """The live admin consent for this tenant, if any (BUILD_PLAN §5.3)."""
        return self.consents.filter(is_active=True, revoked_at__isnull=True).first()

    @property
    def is_connected(self) -> bool:
        return self.active_consent is not None


class AzureSubscription(TimeStampedModel):
    tenant = models.ForeignKey(
        CustomerTenant, on_delete=models.CASCADE, related_name="subscriptions"
    )
    subscription_id = models.CharField(max_length=36, validators=[GUID_VALIDATOR])
    display_name = models.CharField(max_length=200)
    state = models.CharField(max_length=40, blank=True)
    # Consultants scope large estates down before a run (§9 Phase 6a).
    is_in_scope = models.BooleanField(default=True)

    class Meta:
        ordering = ["display_name"]
        unique_together = [("tenant", "subscription_id")]

    def __str__(self):
        return self.display_name or self.subscription_id
