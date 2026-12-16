from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from apps.analytics.services import adjacent_findings, cross_sell_prompt
from apps.audit.services import record
from apps.core.mixins import CapabilityRequiredMixin

from .forms import CustomerContactForm, CustomerForm, CustomerTenantForm
from .models import Customer, CustomerContact, CustomerTenant


class CustomerListView(LoginRequiredMixin, ListView):
    model = Customer
    template_name = "customers/list.html"
    context_object_name = "customers"
    paginate_by = 50

    def get_queryset(self):
        # Every role can see every customer on the portfolio view (§5.1); only
        # editing is scoped.
        qs = (
            Customer.objects.filter(is_active=True)
            .select_related("country", "industry", "account_manager")
            .annotate(
                engagement_count=Count("engagements", distinct=True),
                tenant_count=Count("tenants", distinct=True),
            )
            # annotate() can drop Meta.ordering, and paginating an unordered
            # queryset yields inconsistent pages.
            .order_by("name")
        )
        if query := self.request.GET.get("q"):
            qs = qs.filter(Q(name__icontains=query) | Q(legal_name__icontains=query))
        if country := self.request.GET.get("country"):
            qs = qs.filter(country__iso2=country)
        return qs


class CustomerDetailView(LoginRequiredMixin, DetailView):
    """Customer 360 — every engagement, assessment, finding and latent finding (§9c)."""

    model = Customer
    template_name = "customers/detail.html"
    context_object_name = "customer"
    slug_field = "slug"
    slug_url_kwarg = "slug"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        customer = self.object
        context["engagements"] = customer.engagements.select_related("lead", "country")
        context["tenants"] = customer.tenants.all()
        context["branches"] = customer.branches.all()
        context["contacts"] = customer.contacts.all()
        context["contact_form"] = CustomerContactForm()
        # The §9c adjacent findings panel: gaps discovered by collection but
        # outside every report issued so far.
        context["adjacent"] = adjacent_findings(customer)
        context["cross_sell"] = cross_sell_prompt(customer)
        return context


class CustomerCreateView(CapabilityRequiredMixin, CreateView):
    model = Customer
    form_class = CustomerForm
    template_name = "customers/form.html"
    required_capability = "create_customer"

    def form_valid(self, form):
        response = super().form_valid(form)
        record(
            actor=self.request.user,
            action="customer.created",
            target=self.object,
            request=self.request,
        )
        messages.success(
            self.request,
            f"{self.object.name} created. Next: record their tenant, then create an "
            f"engagement so a consent link can be generated.",
        )
        return response


class CustomerUpdateView(CapabilityRequiredMixin, UpdateView):
    model = Customer
    form_class = CustomerForm
    template_name = "customers/form.html"
    slug_field = "slug"
    required_capability = "create_customer"

    def form_valid(self, form):
        response = super().form_valid(form)
        record(
            actor=self.request.user,
            action="customer.updated",
            target=self.object,
            request=self.request,
        )
        return response


@login_required
@require_POST
def add_contact(request, slug):
    """Record a customer-side person.

    The Global Administrator who grants consent belongs here. They need no
    account on this platform — recording them is how CPS keeps track of who was
    asked, and who receives the finished report.
    """
    customer = get_object_or_404(Customer, slug=slug)
    if not request.user.can("create_customer"):
        messages.error(request, "Your role cannot edit customer records.")
        return redirect("customers:detail", slug=slug)

    form = CustomerContactForm(request.POST)
    if not form.is_valid():
        for field, errors in form.errors.items():
            for error in errors:
                messages.error(request, f"{field}: {error}")
        return redirect("customers:detail", slug=slug)

    contact = form.save(commit=False)
    contact.customer = customer
    contact.save()
    record(
        actor=request.user,
        action="customer.contact_added",
        target=contact,
        request=request,
        metadata={"email": contact.email, "customer": customer.name},
    )
    messages.success(request, f"{contact.full_name} added as a contact.")
    return redirect("customers:detail", slug=slug)


@login_required
@require_POST
def delete_contact(request, slug, pk):
    customer = get_object_or_404(Customer, slug=slug)
    if not request.user.can("create_customer"):
        messages.error(request, "Your role cannot edit customer records.")
        return redirect("customers:detail", slug=slug)

    contact = get_object_or_404(CustomerContact, pk=pk, customer=customer)
    name = contact.full_name
    record(
        actor=request.user,
        action="customer.contact_removed",
        request=request,
        metadata={"email": contact.email, "customer": customer.name},
    )
    contact.delete()
    messages.success(request, f"{name} removed.")
    return redirect("customers:detail", slug=slug)


def _deletion_impact(customer) -> dict:
    """What deleting this customer would destroy.

    Counted and shown before the fact. A customer cascades to tenants,
    engagements, assessments, collection runs and findings — evidence an issued
    report may already cite — and "are you sure?" without numbers is not
    informed consent.
    """
    from apps.collectors.models import CollectionRun
    from apps.engagements.models import Assessment
    from apps.findings.models import Finding
    from apps.reporting.models import Report

    tenants = customer.tenants.all()
    engagements = customer.engagements.all()
    return {
        "tenants": tenants.count(),
        "engagements": engagements.count(),
        "assessments": Assessment.objects.filter(engagement__in=engagements).count(),
        "runs": CollectionRun.objects.filter(tenant__in=tenants).count(),
        "findings": Finding.objects.filter(assessment__engagement__in=engagements).count(),
        "reports": Report.objects.filter(engagement__in=engagements).count(),
        "branches": customer.branches.count(),
        "contacts": customer.contacts.count(),
    }


@login_required
def delete_customer(request, slug):
    """Permanently remove a customer and everything hanging off it."""
    customer = get_object_or_404(Customer, slug=slug)
    if not request.user.can("delete_customer"):
        messages.error(
            request,
            "Only a Platform Administrator or Practice Lead can delete a customer.",
        )
        return redirect("customers:detail", slug=slug)

    impact = _deletion_impact(customer)

    if request.method == "POST":
        # Typing the name is the safeguard. A single confirm button is too easy
        # to click through when the row above happens to be the wrong customer.
        if request.POST.get("confirm_name", "").strip() != customer.name:
            messages.error(request, "The name did not match. Nothing was deleted.")
            return redirect("customers:delete", slug=slug)

        if impact["reports"]:
            messages.error(
                request,
                f"{customer.name} has {impact['reports']} report(s). A customer with "
                f"issued or draft reports cannot be deleted — deactivate them instead, "
                f"so the deliverables and their evidence remain auditable.",
            )
            return redirect("customers:detail", slug=slug)

        name = customer.name
        # Recorded BEFORE deletion: the audit row must survive the object, and
        # the log is append-only so this is the only trace that will remain.
        record(
            actor=request.user,
            action="customer.deleted",
            request=request,
            metadata={"customer": name, "slug": slug, "destroyed": impact},
        )
        customer.delete()
        messages.success(request, f"{name} and all associated records were deleted.")
        return redirect("customers:list")

    return render(
        request,
        "customers/confirm_delete.html",
        {"customer": customer, "impact": impact, "total": sum(impact.values())},
    )


@login_required
@require_POST
def deactivate_customer(request, slug):
    """Hide a customer without destroying their history.

    The right answer for a real customer that has gone quiet: findings, reports
    and evidence stay intact and auditable, they simply leave the active lists.
    """
    customer = get_object_or_404(Customer, slug=slug)
    if not request.user.can("create_customer"):
        messages.error(request, "Your role cannot edit customer records.")
        return redirect("customers:detail", slug=slug)

    customer.is_active = not customer.is_active
    customer.save(update_fields=["is_active", "updated_at"])
    record(
        actor=request.user,
        action="customer.reactivated" if customer.is_active else "customer.deactivated",
        target=customer,
        request=request,
    )
    messages.success(
        request,
        f"{customer.name} {'reactivated' if customer.is_active else 'deactivated'}.",
    )
    return redirect("customers:detail", slug=slug)


class TenantCreateView(CapabilityRequiredMixin, CreateView):
    model = CustomerTenant
    form_class = CustomerTenantForm
    template_name = "customers/tenant_form.html"
    required_capability = "connect_tenant"

    def dispatch(self, request, *args, **kwargs):
        self.customer = get_object_or_404(Customer, slug=kwargs["slug"])
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        form.instance.customer = self.customer
        response = super().form_valid(form)
        record(
            actor=self.request.user,
            action="customer.tenant_added",
            target=self.object,
            request=self.request,
            metadata={"tenant_id": self.object.tenant_id},
        )
        messages.success(
            self.request,
            f"Tenant {self.object.label} recorded. Verify the tenant ID against the "
            f"customer in writing before generating a consent link.",
        )
        return response

    def get_success_url(self):
        return reverse_lazy("customers:detail", kwargs={"slug": self.customer.slug})

    def get_context_data(self, **kwargs):
        return super().get_context_data(customer=self.customer, **kwargs)
