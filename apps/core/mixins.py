"""Access control helpers implementing the BUILD_PLAN §5.1 permission matrix."""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied


class CapabilityRequiredMixin(LoginRequiredMixin):
    """Gate a view on a named capability from the §5.1 matrix.

    Set ``required_capability`` on the view. The check delegates to
    ``User.can(capability)`` so the matrix has exactly one definition.
    """

    required_capability: str | None = None

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)
        if self.required_capability and not request.user.can(self.required_capability):
            raise PermissionDenied(
                f"Your role ({request.user.get_role_display()}) cannot "
                f"{self.required_capability.replace('_', ' ')}."
            )
        return super().dispatch(request, *args, **kwargs)


class EngagementScopedMixin:
    """Restrict editing to engagements the user is assigned to.

    BUILD_PLAN §5.1: "a consultant sees all customers on the portfolio dashboard
    but edits only engagements they are assigned to." Viewing is deliberately
    unrestricted — the portfolio dashboard depends on it.
    """

    def check_engagement_access(self, engagement):
        user = self.request.user
        if user.can("edit_any_engagement"):
            return
        if engagement.lead_id == user.pk:
            return
        if engagement.team.filter(pk=user.pk).exists():
            return
        raise PermissionDenied(
            "You are not assigned to this engagement. Ask the engagement lead to add you."
        )
