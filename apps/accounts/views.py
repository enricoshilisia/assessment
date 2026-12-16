"""Account views. Sign-in is Microsoft SSO; there is no platform password form."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout as auth_logout
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.audit.services import record

from .forms import InvitationForm, ProfileForm, UserRoleForm
from .models import Invitation, User
from .services import send_invitation_email


def login_view(request):
    """Landing page offering Microsoft sign-in.

    The actual authentication is handled by mozilla-django-oidc at
    /oidc/authenticate/. When OIDC is unconfigured (local development before
    the Entra app exists) the page explains the break-glass path rather than
    presenting a password form that would not work.
    """
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)
    return render(
        request,
        "accounts/login.html",
        {
            "sso_configured": bool(settings.OIDC_RP_CLIENT_ID),
            "sso_url": reverse("oidc_authentication_init"),
        },
    )


def accept_invitation(request, token):
    """Landing page for an invitation link.

    Deliberately thin: it confirms who invited them and with what role, then
    hands off to Microsoft sign-in. The account is created by the OIDC backend
    only if the address they authenticate with matches this invitation, so the
    link itself grants nothing.
    """
    invitation = Invitation.objects.filter(token=token).first()
    return render(
        request,
        "accounts/accept_invitation.html",
        {
            "invitation": invitation,
            "is_usable": bool(invitation and invitation.is_usable),
            "sso_configured": bool(settings.OIDC_RP_CLIENT_ID),
            "sso_url": reverse("oidc_authentication_init"),
        },
    )


@require_POST
def logout_view(request):
    auth_logout(request)
    messages.success(request, "You have been signed out.")
    return redirect("accounts:login")


@login_required
def profile(request):
    if request.method == "POST":
        form = ProfileForm(request.POST, instance=request.user)
        if form.is_valid():
            form.save()
            record(
                actor=request.user,
                action="user.profile_updated",
                target=request.user,
                request=request,
            )
            messages.success(request, "Profile updated.")
            return redirect("accounts:profile")
    else:
        form = ProfileForm(instance=request.user)
    return render(request, "accounts/profile.html", {"form": form})


@login_required
def user_list(request):
    if not request.user.can("invite_users"):
        messages.error(request, "Only a Platform Administrator can manage users.")
        return redirect(settings.LOGIN_REDIRECT_URL)
    return render(
        request,
        "accounts/user_list.html",
        {
            "users": User.objects.all(),
            "invitations": Invitation.objects.filter(accepted_at__isnull=True),
            "invite_form": InvitationForm(),
        },
    )


@login_required
@require_POST
def invite(request):
    if not request.user.can("invite_users"):
        messages.error(request, "Only a Platform Administrator can invite users.")
        return redirect("accounts:user_list")

    form = InvitationForm(request.POST)
    if not form.is_valid():
        for error in form.errors.values():
            messages.error(request, error.as_text())
        return redirect("accounts:user_list")

    invitation = form.save(commit=False)
    invitation.invited_by = request.user
    invitation.save()
    send_invitation_email(invitation)
    record(
        actor=request.user,
        action="user.invited",
        target=invitation,
        request=request,
        metadata={"email": invitation.email, "role": invitation.role},
    )
    messages.success(
        request,
        f"Invitation sent to {invitation.email}. They will be provisioned as "
        f"{invitation.get_role_display()} when they sign in with Microsoft.",
    )
    return redirect("accounts:user_list")


@login_required
@require_POST
def revoke_invitation(request, pk):
    if not request.user.can("invite_users"):
        messages.error(request, "Only a Platform Administrator can revoke invitations.")
        return redirect("accounts:user_list")

    invitation = get_object_or_404(Invitation, pk=pk, accepted_at__isnull=True)
    email = invitation.email
    record(
        actor=request.user,
        action="user.invitation_revoked",
        request=request,
        metadata={"email": email, "role": invitation.role},
    )
    invitation.delete()
    messages.success(request, f"Invitation for {email} revoked.")
    return redirect("accounts:user_list")


@login_required
def edit_user(request, pk):
    if not request.user.can("invite_users"):
        messages.error(request, "Only a Platform Administrator can change roles.")
        return redirect("accounts:user_list")

    target = get_object_or_404(User, pk=pk)
    if request.method == "POST":
        form = UserRoleForm(request.POST, instance=target)
        if form.is_valid():
            # Guard against an admin removing their own last route back in.
            if target == request.user and (
                form.cleaned_data["role"] != target.role or not form.cleaned_data["is_active"]
            ):
                messages.error(request, "You cannot change your own role or deactivate yourself.")
                return redirect("accounts:user_list")
            before = {"role": target.role, "is_active": target.is_active}
            form.save()
            record(
                actor=request.user,
                action="user.role_changed",
                target=target,
                request=request,
                metadata={
                    "before": before,
                    "after": {"role": target.role, "is_active": target.is_active},
                },
            )
            messages.success(request, f"{target} updated.")
            return redirect("accounts:user_list")
    else:
        form = UserRoleForm(instance=target)
    return render(request, "accounts/edit_user.html", {"form": form, "target": target})
