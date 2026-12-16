from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from django.views.generic import DetailView, ListView

from apps.audit.services import record

from .models import Framework
from .services import (
    FrameworkImportError,
    clone_to_new_version,
    export_framework,
    import_framework,
    publish_framework,
)


class FrameworkListView(LoginRequiredMixin, ListView):
    model = Framework
    template_name = "catalog/list.html"
    context_object_name = "frameworks"

    def get_queryset(self):
        return Framework.objects.prefetch_related("pillars")


class FrameworkDetailView(LoginRequiredMixin, DetailView):
    model = Framework
    template_name = "catalog/detail.html"
    context_object_name = "framework"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["pillars"] = self.object.pillars.prefetch_related(
            "controls__scoring_rules", "controls__canonical_mappings__canonical"
        )
        # An unmapped control cannot roll up to the portfolio dashboard, which
        # is the whole point of the taxonomy (§2.3).
        context["unmapped_count"] = self.object.unmapped_control_count
        return context


@require_POST
def publish(request, pk):
    framework = get_object_or_404(Framework, pk=pk)
    if not request.user.can("publish_frameworks"):
        messages.error(request, "Your role cannot publish frameworks.")
        return redirect("catalog:detail", pk=pk)

    try:
        publish_framework(framework, request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("catalog:detail", pk=pk)

    record(actor=request.user, action="framework.published", target=framework, request=request)
    messages.success(
        request,
        f"{framework} published and now read-only. Assessments pin this version.",
    )
    return redirect("catalog:detail", pk=pk)


@require_POST
def new_version(request, pk):
    framework = get_object_or_404(Framework, pk=pk)
    if not request.user.can("author_frameworks"):
        messages.error(request, "Your role cannot author frameworks.")
        return redirect("catalog:detail", pk=pk)

    version = request.POST.get("version", "").strip()
    if not version:
        messages.error(request, "Supply a version number.")
        return redirect("catalog:detail", pk=pk)

    try:
        clone = clone_to_new_version(framework, version, request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("catalog:detail", pk=pk)

    record(actor=request.user, action="framework.version_created", target=clone, request=request)
    messages.success(request, f"Created {clone} as a draft.")
    return redirect("catalog:detail", pk=clone.pk)


def export_yaml(request, pk):
    """Frameworks as YAML in git — the §16 answer to a bus factor of one."""
    framework = get_object_or_404(Framework, pk=pk)
    payload = export_framework(framework)
    response = HttpResponse(payload, content_type="application/x-yaml")
    filename = f"{framework.slug}-v{framework.version}.yaml"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def import_yaml(request):
    if not request.user.can("author_frameworks"):
        messages.error(request, "Your role cannot author frameworks.")
        return redirect("catalog:list")

    if request.method == "POST":
        upload = request.FILES.get("yaml_file")
        if not upload:
            messages.error(request, "Choose a YAML file to import.")
            return redirect("catalog:import_yaml")
        try:
            framework = import_framework(
                upload.read().decode("utf-8"),
                overwrite=bool(request.POST.get("overwrite")),
            )
        except (FrameworkImportError, UnicodeDecodeError) as exc:
            messages.error(request, str(exc))
            return redirect("catalog:import_yaml")

        record(actor=request.user, action="framework.imported", target=framework, request=request)
        messages.success(request, f"Imported {framework} as a draft.")
        return redirect("catalog:detail", pk=framework.pk)

    return render(request, "catalog/import.html")
