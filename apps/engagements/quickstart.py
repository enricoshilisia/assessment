"""Start an assessment in one step.

The granular flow — customer, then tenant, then engagement, then assessment,
then consent — mirrors the data model faithfully and is miserable to walk
through. Five pages and four navigations before anything can be collected, and
each step dead-ends with an error naming the next one.

This does the whole chain in one submit for the common case: one customer, one
tenant, one framework. The granular pages remain for the cases that need them —
a second framework on an existing engagement, a branch with its own tenant.

Nothing here bypasses a rule. It creates the same objects the individual forms
create, and consent is still a separate, deliberate step afterwards.
"""

from __future__ import annotations

from django import forms
from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone

from apps.audit.services import record
from apps.catalog.models import Framework, FrameworkStatus
from apps.core.forms import FluentFormMixin
from apps.customers.models import Customer, CustomerTenant, Industry
from apps.engagements.models import Assessment, Engagement
from apps.jurisdictions.models import Country


class QuickStartForm(FluentFormMixin, forms.Form):
    """Customer + tenant + framework, in one pass."""

    existing_customer = forms.ModelChoiceField(
        queryset=Customer.objects.filter(is_active=True),
        required=False,
        empty_label="— New customer —",
        label="Customer",
        help_text="Pick an existing customer, or leave blank and name a new one below.",
    )
    customer_name = forms.CharField(max_length=200, required=False, label="New customer name")
    country = forms.ModelChoiceField(
        queryset=Country.objects.filter(is_supported=True),
        required=False,
        label="Country",
        help_text="Drives the regulatory overlay. Defaults to the customer's country.",
    )
    industry = forms.ModelChoiceField(
        queryset=Industry.objects.all(),
        required=False,
        empty_label="— Not recorded —",
        label="Industry",
    )

    tenant_domain = forms.CharField(
        max_length=253,
        required=False,
        label="Tenant domain",
        help_text="Any domain on their tenant. The directory ID is looked up automatically.",
        widget=forms.TextInput(attrs={"placeholder": "contoso.co.ke", "autocomplete": "off"}),
    )
    tenant_id = forms.CharField(
        max_length=36,
        required=False,
        label="Directory (tenant) ID",
        help_text="Use this where there is no custom domain.",
        widget=forms.TextInput(
            attrs={
                "placeholder": "00000000-0000-0000-0000-000000000000",
                "class": "font-mono",
                "autocomplete": "off",
            }
        ),
    )

    framework = forms.ModelChoiceField(
        queryset=Framework.objects.filter(status=FrameworkStatus.PUBLISHED),
        label="Framework",
        help_text="Only published versions can be assessed against.",
    )
    title = forms.CharField(
        max_length=250,
        required=False,
        label="Engagement title",
        help_text="Defaults to the framework name.",
    )

    def clean(self):
        from apps.connections.discovery import (
            DiscoveryUnavailable,
            TenantNotFound,
            discover_tenant_id,
            validate_tenant_id,
        )

        cleaned = super().clean()
        existing = cleaned.get("existing_customer")
        name = (cleaned.get("customer_name") or "").strip()

        if not existing and not name:
            raise forms.ValidationError("Choose an existing customer or give a name for a new one.")
        if not existing and not cleaned.get("country"):
            self.add_error("country", "A country is required for a new customer.")

        domain = (cleaned.get("tenant_domain") or "").strip().lower()
        supplied = (cleaned.get("tenant_id") or "").strip().lower()
        cleaned["tenant_domain"] = domain

        # An existing customer may already have a tenant; only then is the
        # tenant section genuinely optional.
        has_tenant = bool(existing and existing.tenants.exists())
        if not domain and not supplied:
            if not has_tenant:
                raise forms.ValidationError(
                    "Give the tenant's domain or its directory ID. Collection cannot "
                    "run without knowing which tenant to assess."
                )
            return cleaned

        # Same resolution rules as the standalone tenant form: the domain is
        # enough, a supplied GUID is verified, and a disagreement is refused.
        try:
            if supplied and not domain:
                cleaned["tenant_id"] = validate_tenant_id(supplied)
            elif domain:
                discovered = discover_tenant_id(domain)
                if not supplied:
                    cleaned["tenant_id"] = discovered
                elif supplied != discovered:
                    self.add_error(
                        "tenant_id",
                        f"{domain} belongs to tenant {discovered}, not {supplied}. "
                        f"Leave this blank to use the resolved value.",
                    )
        except TenantNotFound as exc:
            self.add_error("tenant_domain" if domain else "tenant_id", str(exc))
        except DiscoveryUnavailable as exc:
            if not supplied:
                self.add_error("tenant_id", f"{exc} Enter the directory ID to continue.")

        return cleaned


@transaction.atomic
def quick_start(request):
    """Create customer, tenant, engagement and assessment in one submit."""
    if not request.user.can("create_engagement"):
        messages.error(request, "Your role cannot create engagements.")
        return redirect("analytics:dashboard")

    published = Framework.objects.filter(status=FrameworkStatus.PUBLISHED)

    if request.method != "POST":
        return render(
            request,
            "engagements/quick_start.html",
            {"form": QuickStartForm(), "published_count": published.count()},
        )

    form = QuickStartForm(request.POST)
    if not form.is_valid():
        return render(
            request,
            "engagements/quick_start.html",
            {"form": form, "published_count": published.count()},
        )

    data = form.cleaned_data
    customer = data.get("existing_customer")
    created_customer = False

    if customer is None:
        customer = Customer.objects.create(
            name=data["customer_name"].strip(),
            country=data["country"],
            industry=data.get("industry"),
        )
        created_customer = True
        record(actor=request.user, action="customer.created", target=customer, request=request)

    tenant = None
    if data.get("tenant_id"):
        tenant, tenant_created = CustomerTenant.objects.get_or_create(
            customer=customer,
            tenant_id=data["tenant_id"],
            defaults={
                "label": "Primary",
                "primary_domain": data.get("tenant_domain", ""),
                "is_default": True,
            },
        )
        # A domain discovered later is worth recording even on an existing row;
        # the Tier B sidecar needs it.
        if not tenant_created and data.get("tenant_domain") and not tenant.primary_domain:
            tenant.primary_domain = data["tenant_domain"]
            tenant.save(update_fields=["primary_domain", "updated_at"])
    else:
        tenant = customer.tenants.filter(is_default=True).first() or customer.tenants.first()

    framework = data["framework"]
    engagement = Engagement.objects.create(
        customer=customer,
        title=(data.get("title") or "").strip() or framework.name,
        country=data.get("country") or customer.country,
        lead=request.user,
        started_on=timezone.now().date(),
    )
    engagement.team.add(request.user)
    record(actor=request.user, action="engagement.created", target=engagement, request=request)

    Assessment.objects.create(engagement=engagement, framework=framework, tenant=tenant)
    record(
        actor=request.user,
        action="assessment.created",
        target=engagement,
        request=request,
        metadata={"framework": str(framework), "tenant": str(tenant)},
    )

    created = ["engagement", "assessment"]
    if created_customer:
        created.insert(0, "customer")
    if tenant:
        created.insert(-2 if created_customer else 0, "tenant")

    messages.success(
        request,
        f"{engagement.reference} created ({', '.join(created)}). "
        f"Next: send the consent link, then run collection.",
    )
    return redirect("engagements:detail", pk=engagement.pk)
