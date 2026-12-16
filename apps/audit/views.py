from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.views.generic import ListView

from .models import AuditEvent


class AuditLogView(LoginRequiredMixin, ListView):
    """Read the audit log. Platform Admin and Practice Lead only (§5.1)."""

    model = AuditEvent
    template_name = "audit/log.html"
    context_object_name = "events"
    paginate_by = 100

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.can("read_audit_log"):
            raise PermissionDenied("Your role cannot read the audit log.")
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        qs = AuditEvent.objects.select_related("actor", "target_type")
        action = self.request.GET.get("action")
        if action:
            qs = qs.filter(action=action)
        actor = self.request.GET.get("actor")
        if actor:
            qs = qs.filter(actor_id=actor)
        query = self.request.GET.get("q")
        if query:
            qs = qs.filter(target_label__icontains=query)
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["actions"] = (
            AuditEvent.objects.values_list("action", flat=True).distinct().order_by("action")
        )
        context["filters"] = {
            "action": self.request.GET.get("action", ""),
            "q": self.request.GET.get("q", ""),
        }
        return context
