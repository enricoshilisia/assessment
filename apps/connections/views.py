from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.audit.services import record
from apps.collectors.health import azure_reader_command, global_reader_command
from apps.core.dispatch import dispatch
from apps.customers.models import CustomerTenant
from apps.engagements.models import Engagement

from .models import ConnectionHealth
from .services import REQUESTED_SCOPES, ConsentError, build_consent_url, handle_callback


@login_required
def lookup_tenant(request):
    """HTMX fragment: resolve a domain to its tenant ID as the consultant types.

    Read-only and unauthenticated against Microsoft, so it costs the customer
    nothing and needs no consent — it is the same public discovery document any
    sign-in page reads.
    """
    from .discovery import DiscoveryUnavailable, TenantNotFound, discover_tenant_id

    domain = (request.GET.get("primary_domain") or "").strip()
    context = {"domain": domain}

    if not domain or "." not in domain:
        context["state"] = "idle"
    else:
        try:
            context["tenant_id"] = discover_tenant_id(domain)
            context["state"] = "found"
        except TenantNotFound as exc:
            context["state"] = "not_found"
            context["message"] = str(exc)
        except DiscoveryUnavailable as exc:
            context["state"] = "unavailable"
            context["message"] = str(exc)

    return render(request, "connections/_tenant_lookup.html", context)


@login_required
def tenant_detail(request, pk):
    tenant = get_object_or_404(CustomerTenant.objects.select_related("customer"), pk=pk)
    latest = {}
    for check in ConnectionHealth.objects.filter(tenant=tenant).order_by("-checked_at"):
        latest.setdefault((check.auth_tier, check.service), check)

    return render(
        request,
        "connections/tenant_detail.html",
        {
            "tenant": tenant,
            "consent": tenant.active_consent,
            "health_checks": sorted(latest.values(), key=lambda c: (c.auth_tier, c.service)),
            "azure_command": azure_reader_command(tenant.tenant_id),
            "global_reader_command": global_reader_command(),
            "requested_scopes": REQUESTED_SCOPES,
        },
    )


@login_required
@require_POST
def generate_consent_link(request, engagement_pk, tenant_pk):
    if not request.user.can("connect_tenant"):
        messages.error(request, "Your role cannot connect a tenant.")
        return redirect("engagements:detail", pk=engagement_pk)

    engagement = get_object_or_404(Engagement, pk=engagement_pk)
    tenant = get_object_or_404(CustomerTenant, pk=tenant_pk)

    url, consent_request = build_consent_url(engagement, tenant, request.user)
    record(
        actor=request.user,
        action="connection.consent_link_generated",
        target=consent_request,
        request=request,
        metadata={"tenant": tenant.tenant_id, "engagement": engagement.reference},
    )
    return render(
        request,
        "connections/consent_link.html",
        {
            "engagement": engagement,
            "tenant": tenant,
            "consent_url": url,
            "consent_request": consent_request,
            "azure_command": azure_reader_command(tenant.tenant_id),
            "global_reader_command": global_reader_command(),
            "requested_scopes": REQUESTED_SCOPES,
        },
    )


@csrf_exempt
def consent_callback(request):
    """Landing point for the Entra admin consent redirect.

    CSRF-exempt because the request originates from Microsoft, not from a form
    on this site. The state token is the anti-forgery control here, and it is
    single-use and expiring.
    """
    try:
        consent, consent_request = handle_callback(
            state=request.GET.get("state", ""),
            tenant_guid=request.GET.get("tenant", ""),
            admin_consent=request.GET.get("admin_consent"),
            error=request.GET.get("error"),
            error_description=request.GET.get("error_description"),
        )
    except ConsentError as exc:
        record(
            actor=None,
            action="connection.consent_failed",
            request=request,
            metadata={"reason": str(exc), "tenant": request.GET.get("tenant", "")},
        )
        return render(request, "connections/consent_failed.html", {"reason": str(exc)}, status=400)

    record(
        actor=consent_request.created_by,
        action="connection.consent_granted",
        target=consent,
        request=request,
        metadata={
            "tenant": consent.tenant_guid,
            "engagement": consent_request.engagement.reference,
        },
    )
    return render(
        request,
        "connections/consent_success.html",
        {
            "consent": consent,
            "tenant": consent.tenant,
            "azure_command": azure_reader_command(consent.tenant_guid),
            "global_reader_command": global_reader_command(),
        },
    )


@login_required
@require_POST
def run_health_check(request, pk):
    from apps.collectors.tasks import run_health_check as health_task

    tenant = get_object_or_404(CustomerTenant, pk=pk)
    if not request.user.can("connect_tenant"):
        messages.error(request, "Your role cannot run a health check.")
        return redirect("connections:tenant_detail", pk=pk)

    dispatch(health_task, tenant.pk)
    record(
        actor=request.user, action="connection.health_check_started", target=tenant, request=request
    )
    messages.success(
        request,
        "Pre-flight health check started. It probes all three auth tiers and reports "
        "exactly which scopes and roles are missing.",
    )
    return redirect("connections:tenant_detail", pk=pk)


@login_required
@require_POST
def revoke_consent(request, pk):
    tenant = get_object_or_404(CustomerTenant, pk=pk)
    if not request.user.can("manage_credentials"):
        messages.error(request, "Your role cannot revoke consent.")
        return redirect("connections:tenant_detail", pk=pk)

    consent = tenant.active_consent
    if consent is None:
        messages.info(request, "There is no active consent to revoke.")
    else:
        consent.revoke()
        record(
            actor=request.user, action="connection.consent_revoked", target=consent, request=request
        )
        messages.success(
            request,
            "Consent marked revoked. The customer can also remove access themselves by "
            "deleting the enterprise application in their tenant.",
        )
    return redirect("connections:tenant_detail", pk=pk)
