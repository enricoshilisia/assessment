from django import forms

from .models import Invitation, Role, User


class InvitationForm(forms.ModelForm):
    """Platform Admin names an address and a role; the account is provisioned
    when that person signs in with Microsoft (see ``auth.CPSOIDCAuthenticationBackend``).
    """

    class Meta:
        model = Invitation
        fields = ["email", "role"]
        widgets = {
            "email": forms.EmailInput(attrs={"placeholder": "colleague@cps.co.ke"}),
        }
        help_texts = {
            "email": "Must match the CPS work account they sign in with.",
        }

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("That address already has an account.")
        if Invitation.objects.filter(email__iexact=email, accepted_at__isnull=True).exists():
            raise forms.ValidationError("An unaccepted invitation for that address already exists.")
        return email


class ProfileForm(forms.ModelForm):
    """Name and signature block are editable; email and role are not.

    Email is the SSO join key and role is an administrative decision.
    """

    class Meta:
        model = User
        fields = ["first_name", "last_name", "job_title", "phone", "signature_block"]
        widgets = {"signature_block": forms.Textarea(attrs={"rows": 4})}
        help_texts = {
            "signature_block": "Appears beneath your name on issued reports.",
        }


class UserRoleForm(forms.ModelForm):
    """Platform Admin changing someone's role or deactivating them."""

    class Meta:
        model = User
        fields = ["role", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].choices = Role.choices
        self.fields["is_active"].label = "Active"
        self.fields[
            "is_active"
        ].help_text = "Deactivating blocks SSO sign-in immediately. History is retained."
