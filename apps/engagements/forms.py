from django import forms

from apps.catalog.models import Framework, FrameworkStatus
from apps.core.forms import FluentFormMixin

from .models import Assessment, Engagement


class EngagementForm(FluentFormMixin, forms.ModelForm):
    """Creating an engagement, optionally already scoped to a customer.

    When it is reached from a customer's page the customer is known, so asking
    again is friction and an opportunity to pick the wrong one. Passing
    ``customer`` fixes it and removes the field entirely.
    """

    class Meta:
        model = Engagement
        fields = ["customer", "title", "country", "lead", "team", "started_on", "scope_note"]
        widgets = {
            "started_on": forms.DateInput(attrs={"type": "date"}),
            "scope_note": forms.Textarea(attrs={"rows": 3}),
            "team": forms.CheckboxSelectMultiple,
        }
        help_texts = {
            "country": (
                "Drives the regulatory overlay applied to every finding. Defaults to "
                "the customer's country; change it for an engagement covering a branch "
                "in another jurisdiction."
            ),
            "title": 'What this engagement covers, e.g. "Copilot readiness assessment".',
            "lead": "Defaults to you.",
        }

    def __init__(self, *args, customer=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.locked_customer = customer

        self.fields["lead"].required = False
        self.fields["team"].required = False
        self.fields["started_on"].required = False
        self.fields["lead"].empty_label = "— Me —"

        if customer is not None:
            # Removed rather than disabled: a disabled field submits nothing and
            # the value would have to be reinstated in clean() anyway. The
            # template shows which customer this is for.
            del self.fields["customer"]
            self.fields["country"].initial = customer.country_id

    def clean(self):
        cleaned = super().clean()
        if self.locked_customer is not None:
            cleaned["customer"] = self.locked_customer
        return cleaned

    def save(self, commit=True):
        engagement = super().save(commit=False)
        if self.locked_customer is not None:
            engagement.customer = self.locked_customer
        if commit:
            engagement.save()
            self.save_m2m()
        return engagement


class AssessmentForm(forms.ModelForm):
    class Meta:
        model = Assessment
        fields = ["framework", "tenant", "scope_pillars"]
        widgets = {"scope_pillars": forms.CheckboxSelectMultiple}
        help_texts = {
            "scope_pillars": "Leave empty to assess every pillar in the framework.",
        }

    def __init__(self, *args, engagement=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.engagement = engagement
        # Only published frameworks can be assessed against: an assessment pins
        # a version, and a draft is still mutable (§2.1).
        self.fields["framework"].queryset = Framework.objects.filter(
            status=FrameworkStatus.PUBLISHED
        )
        if engagement:
            self.fields["tenant"].queryset = engagement.customer.all_tenants()
        self.fields["scope_pillars"].required = False
