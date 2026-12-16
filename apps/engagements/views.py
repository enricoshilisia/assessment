from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DetailView, ListView

from apps.analytics.services import adjacent_findings
from apps.audit.services import record
from apps.core.dispatch import dispatch
from apps.core.mixins import CapabilityRequiredMixin
from apps.evidence.models import ConsultantAssertion

from .forms import AssessmentForm, EngagementForm
from .models import Assessment, Engagement


class EngagementListView(LoginRequiredMixin, ListView):
    """All projects. "Project" in the UI, Engagement in the database."""

    model = Engagement
    template_name = "engagements/list.html"
    context_object_name = "engagements"
    paginate_by = 50

    def get_queryset(self):
        qs = Engagement.objects.select_related("customer", "lead", "country").prefetch_related(
            "assessments__framework", "assessments__collection_run"
        )
        if status := self.request.GET.get("status"):
            qs = qs.filter(status=status)
        if self.request.GET.get("mine"):
            qs = qs.filter(lead=self.request.user) | qs.filter(team=self.request.user)
        if query := (self.request.GET.get("q") or "").strip():
            qs = (
                qs.filter(title__icontains=query)
                | qs.filter(reference__icontains=query)
                | qs.filter(customer__name__icontains=query)
            )
        return qs.distinct()

    def get_template_names(self):
        # HTMX search swaps only the table, keeping focus in the search box.
        if self.request.headers.get("HX-Request"):
            return ["engagements/_list_table.html"]
        return [self.template_name]

    def get_context_data(self, **kwargs):
        from .models import EngagementStatus
        from .phases import build_progress

        context = super().get_context_data(**kwargs)
        # Phase state per row, so the list shows where each project stands
        # rather than only a status word someone remembered to update.
        context["rows"] = [
            {"project": project, "progress": build_progress(project)}
            for project in context["engagements"]
        ]
        context["statuses"] = EngagementStatus.choices
        context["filters"] = {
            "q": (self.request.GET.get("q") or "").strip(),
            "status": self.request.GET.get("status") or "",
            "mine": self.request.GET.get("mine") or "",
        }
        return context


class EngagementDetailView(LoginRequiredMixin, DetailView):
    model = Engagement
    template_name = "engagements/detail.html"
    context_object_name = "engagement"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        engagement = self.object
        context["assessments"] = engagement.assessments.select_related(
            "framework", "tenant", "collection_run"
        )
        context["can_edit"] = engagement.can_be_edited_by(self.request.user)
        context["tenants"] = engagement.customer.tenants.all()
        context["assertions"] = {
            a.field_key: a for a in ConsultantAssertion.objects.filter(engagement=engagement)
        }
        context["assertion_fields"] = ConsultantAssertion.FIELDS
        # BUILD_PLAN §9c: while working one engagement, reveal gaps outside the
        # current report — marked clearly as out of scope.
        context["adjacent"] = adjacent_findings(engagement.customer)
        return context


class EngagementCreateView(CapabilityRequiredMixin, CreateView):
    model = Engagement
    form_class = EngagementForm
    template_name = "engagements/form.html"
    required_capability = "create_engagement"

    def get_customer(self):
        """The customer this engagement is being created for, if already known.

        Set when arriving from a customer's page as ?customer=<slug>. The form
        then drops the field rather than asking again.
        """
        from apps.customers.models import Customer

        slug = self.request.GET.get("customer") or self.request.POST.get("customer_slug")
        if not slug:
            return None
        return get_object_or_404(Customer, slug=slug)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["customer"] = self.get_customer()
        return kwargs

    def get_initial(self):
        initial = super().get_initial()
        initial["lead"] = self.request.user
        if customer := self.get_customer():
            initial["country"] = customer.country_id
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["customer"] = self.get_customer()
        return context

    def form_valid(self, form):
        # lead_id, not lead: accessing an unset forward FK raises
        # RelatedObjectDoesNotExist rather than returning None, so the obvious
        # `or self.request.user` blows up exactly when the field was left blank.
        if not form.instance.lead_id:
            form.instance.lead = self.request.user
        response = super().form_valid(form)
        self.object.team.add(self.request.user)
        record(
            actor=self.request.user,
            action="engagement.created",
            target=self.object,
            request=self.request,
        )
        messages.success(self.request, f"Engagement {self.object.reference} created.")
        return response


class AssessmentCreateView(CapabilityRequiredMixin, CreateView):
    """Adding a framework to an engagement.

    Two frameworks on one engagement share one tenant, one country overlay and
    one collection run (§5.7) — the assessment rows differ only in how the same
    evidence is scored.
    """

    model = Assessment
    form_class = AssessmentForm
    template_name = "engagements/assessment_form.html"
    required_capability = "create_engagement"

    def dispatch(self, request, *args, **kwargs):
        self.engagement = get_object_or_404(Engagement, pk=kwargs["pk"])
        if request.user.is_authenticated and not self.engagement.can_be_edited_by(request.user):
            raise PermissionDenied("You are not assigned to this engagement.")
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "engagement": self.engagement}

    def form_valid(self, form):
        form.instance.engagement = self.engagement
        response = super().form_valid(form)
        record(
            actor=self.request.user,
            action="assessment.created",
            target=self.object,
            request=self.request,
        )
        return response

    def get_success_url(self):
        return reverse("engagements:detail", args=[self.engagement.pk])

    def get_context_data(self, **kwargs):
        return super().get_context_data(engagement=self.engagement, **kwargs)


def _assertion_response(request, engagement, field_key, assertion=None, error=""):
    """Render one assertion row back to HTMX, or fall back to a redirect.

    The row saves in place on the project workspace. Non-HTMX callers (and the
    old engagement page) still get the redirect they expect.
    """
    from django.shortcuts import render

    if not request.headers.get("HX-Request"):
        if error:
            messages.error(request, error)
        return redirect("projects:scope", reference=engagement.reference)

    label = dict(ConsultantAssertion.FIELDS).get(field_key, field_key)
    return render(
        request,
        "projects/_assertion_row.html",
        {
            "project": engagement,
            "row": {"key": field_key, "label": label, "assertion": assertion},
            "can_edit": engagement.can_be_edited_by(request.user),
            "save_error": error,
        },
    )


@require_POST
def save_assertion(request, pk):
    """The §6.10 consultant assertion form — internal only, never sent out."""
    engagement = get_object_or_404(Engagement, pk=pk)
    field_key = request.POST.get("field_key", "")
    valid_keys = {key for key, _ in ConsultantAssertion.FIELDS}

    if not request.user.can("enter_assertions"):
        return _assertion_response(
            request, engagement, field_key, error="Your role cannot enter assertions."
        )

    if field_key not in valid_keys:
        return _assertion_response(request, engagement, field_key, error="Unknown assertion field.")

    assertion, _ = ConsultantAssertion.objects.update_or_create(
        engagement=engagement,
        field_key=field_key,
        defaults={
            "answer": request.POST.get("answer", ""),
            "detail": request.POST.get("detail", ""),
            "stated_by": request.user,
        },
    )
    record(
        actor=request.user,
        action="assertion.recorded",
        target=assertion,
        request=request,
        metadata={"field": field_key, "answer": assertion.answer},
    )
    if not request.headers.get("HX-Request"):
        messages.success(
            request,
            "Recorded. This will appear in the report marked 'Stated', attributed to you.",
        )
    return _assertion_response(request, engagement, field_key, assertion=assertion)


@require_POST
def start_collection(request, pk):
    """Kick off a collection run for an engagement's tenant."""
    from apps.collectors.models import CollectionRun
    from apps.collectors.tasks import execute_collection_run, workers_available

    engagement = get_object_or_404(Engagement, pk=pk)
    if not request.user.can("run_collection"):
        messages.error(request, "Your role cannot run collection.")
        return redirect("engagements:detail", pk=pk)

    # Refuse rather than queue into the void. Without a worker the run is
    # created, the page redirects, and it sits at 'queued' forever while the
    # progress panel polls an empty result set — a failure with no error.
    available = workers_available()
    if available is False:
        messages.error(
            request,
            "No collection worker is running, so the run would queue and never start. "
            "Start one with: celery -A config worker -P threads -Q "
            "default,collectors,sidecar,reporting",
        )
        return redirect("engagements:detail", pk=pk)
    if available is None:
        messages.error(
            request,
            "The task broker (Redis) is unreachable, so collection cannot be queued. "
            "Check that Redis is running on the configured CELERY_BROKER_URL.",
        )
        return redirect("engagements:detail", pk=pk)
    if not engagement.can_be_edited_by(request.user):
        raise PermissionDenied("You are not assigned to this engagement.")

    tenant = engagement.tenants.first()
    if tenant is None:
        messages.error(request, "Add an assessment with a tenant before collecting.")
        return redirect("engagements:detail", pk=pk)
    if not tenant.is_connected:
        messages.error(
            request,
            "This tenant has no active consent. Send a consent link and have a Global "
            "Administrator accept it first.",
        )
        return redirect("engagements:detail", pk=pk)

    from apps.collectors.services import live_run_for

    if live := live_run_for(tenant):
        # Two runs against one tenant double the API load and race to write
        # the same evidence; send the consultant to the one already going.
        messages.info(request, f"Run {live.pk} is already collecting from this tenant.")
        return redirect("collectors:run_detail", pk=live.pk)

    run = CollectionRun.objects.create(
        tenant=tenant, consent=tenant.active_consent, triggered_by=request.user
    )
    # One run serves every assessment on the engagement (§2.4).
    engagement.assessments.filter(collection_run__isnull=True).update(collection_run=run)
    dispatch(execute_collection_run, run.pk)

    record(actor=request.user, action="collection.started", target=run, request=request)
    messages.success(request, "Collection started.")
    return redirect("collectors:run_detail", pk=run.pk)


@require_POST
def score_now(request, pk):
    """Score every assessment on the project against the latest evidence.

    Seconds, not minutes, so it runs in the request. Overrides are kept.
    """
    from apps.scoring.services import score_engagement_now

    engagement = get_object_or_404(Engagement, pk=pk)
    if not request.user.can("run_collection"):
        messages.error(request, "Your role cannot score assessments.")
        return redirect("projects:assess", engagement.reference)
    if not engagement.can_be_edited_by(request.user):
        raise PermissionDenied("You are not assigned to this engagement.")

    results = score_engagement_now(engagement)
    failed = [r for r in results if r.get("error")]
    record(
        actor=request.user,
        action="assessment.scored",
        target=engagement,
        request=request,
        metadata={"assessments": len(results), "failed": len(failed)},
    )
    if failed:
        messages.error(request, f"{len(failed)} of {len(results)} assessments could not be scored.")
    elif results:
        messages.success(request, f"Scored {len(results)} assessment(s) from the latest evidence.")
    else:
        messages.info(request, "This project has no assessments to score yet.")
    return redirect("projects:assess", engagement.reference)
