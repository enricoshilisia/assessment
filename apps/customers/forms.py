from django import forms

from apps.core.forms import FluentFormMixin

from .models import Customer, CustomerContact, CustomerTenant

MAX_LOGO_BYTES = 2 * 1024 * 1024


class CustomerForm(FluentFormMixin, forms.ModelForm):
    class Meta:
        model = Customer
        fields = [
            "name",
            "legal_name",
            "country",
            "industry",
            "size_band",
            "logo",
            "primary_colour",
            "account_manager",
            "is_group",
            "parent",
            "notes",
        ]
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 3}),
            "primary_colour": forms.TextInput(
                attrs={"type": "color", "class": "h-9 w-20 cursor-pointer p-1"}
            ),
        }
        labels = {
            "name": "Customer name",
            "legal_name": "Registered legal name",
            "size_band": "Size band",
            "primary_colour": "Brand colour",
            "is_group": "This is a group, with branches beneath it",
            "parent": "Parent group",
        }
        help_texts = {
            "name": "How CPS refers to them. Appears on the report cover.",
            "legal_name": "As registered. Used where the report needs the legal entity.",
            "country": "Sets the default regulatory overlay for their engagements.",
            "size_band": "Used to select a peer group for benchmarking.",
            "logo": "PNG or SVG, 2 MB maximum. Embedded in generated reports.",
            "primary_colour": "Used in generated charts.",
            "parent": "Leave empty unless this is a branch of a group already on record.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["legal_name"].required = False
        self.fields["industry"].required = False
        self.fields["size_band"].required = False
        self.fields["account_manager"].required = False
        self.fields["parent"].required = False

        self.fields["industry"].empty_label = "— Not recorded —"
        self.fields["account_manager"].empty_label = "— Unassigned —"
        self.fields["parent"].empty_label = "— None, this is a standalone customer —"

        # A customer cannot be its own parent, and offering itself in the list
        # invites the mistake.
        parents = Customer.objects.filter(is_active=True)
        if self.instance.pk:
            parents = parents.exclude(pk=self.instance.pk)
        self.fields["parent"].queryset = parents

    def clean_logo(self):
        logo = self.cleaned_data.get("logo")
        # Logos are embedded in generated Word documents; an oversized image
        # bloats every report produced for this customer.
        if logo and getattr(logo, "size", 0) > MAX_LOGO_BYTES:
            raise forms.ValidationError("Logo must be 2 MB or smaller.")
        return logo

    def clean(self):
        cleaned = super().clean()
        parent = cleaned.get("parent")
        if parent and self.instance.pk and parent.pk == self.instance.pk:
            raise forms.ValidationError("A customer cannot be its own parent.")
        if cleaned.get("is_group") and parent:
            raise forms.ValidationError(
                "A customer cannot be both a group and a branch of another group."
            )
        return cleaned


class CustomerTenantForm(FluentFormMixin, forms.ModelForm):
    """The tenant ID is discovered from the domain, not typed.

    Entra publishes it unauthenticated, so asking a consultant to chase a GUID
    was never necessary. Where one *is* supplied it is cross-checked against the
    domain — two independent sources agreeing is stronger than either alone.
    """

    class Meta:
        model = CustomerTenant
        fields = ["label", "primary_domain", "tenant_id", "is_default"]
        labels = {
            "label": "Label",
            "tenant_id": "Directory (tenant) ID",
            "primary_domain": "Primary domain",
            "is_default": "Use as the default tenant for this customer",
        }
        help_texts = {
            "label": 'Which part of the business this tenant serves, e.g. "Head office".',
            "primary_domain": (
                "Any domain on their tenant — usually their email domain. Leave blank "
                "if you only have the directory ID."
            ),
            "tenant_id": (
                "Leave blank to resolve it from the domain. Supply it directly where "
                "there is no custom domain; it is checked against Entra either way."
            ),
        }
        widgets = {
            "tenant_id": forms.TextInput(
                attrs={
                    "placeholder": "00000000-0000-0000-0000-000000000000",
                    "class": "font-mono",
                    "spellcheck": "false",
                    "autocomplete": "off",
                }
            ),
            "primary_domain": forms.TextInput(
                attrs={"placeholder": "contoso.co.ke", "autocomplete": "off"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Either field alone identifies the tenant, so neither is required on
        # its own. clean() enforces that at least one is present.
        for name in ("tenant_id", "primary_domain"):
            self.fields[name].required = False
            self.fields[name].widget.attrs.pop("required", None)

    def clean(self):
        from apps.connections.discovery import (
            DiscoveryUnavailable,
            TenantNotFound,
            discover_tenant_id,
            validate_tenant_id,
        )

        cleaned = super().clean()
        domain = (cleaned.get("primary_domain") or "").strip().lower()
        supplied = (cleaned.get("tenant_id") or "").strip().lower()
        cleaned["primary_domain"] = domain

        if not domain and not supplied:
            raise forms.ValidationError(
                "Give either the tenant's domain or its directory (tenant) ID. "
                "Either one identifies the tenant; the domain is simply easier to "
                "come by."
            )

        # -- Directory ID only. Common where the customer has no custom domain.
        if supplied and not domain:
            try:
                cleaned["tenant_id"] = validate_tenant_id(supplied)
            except TenantNotFound as exc:
                self.add_error("tenant_id", str(exc))
            except DiscoveryUnavailable:
                # Keep the value: an unreachable endpoint is not evidence the
                # tenant is wrong, and the health check will catch it later.
                cleaned["tenant_id"] = supplied
            return cleaned

        # -- Domain supplied, with or without a directory ID.
        try:
            discovered = discover_tenant_id(domain)
        except TenantNotFound as exc:
            if not supplied:
                self.add_error("primary_domain", str(exc))
            else:
                # A supplied GUID with an unrecognised domain is worth flagging
                # but not blocking: vanity domains occasionally fail to resolve.
                self.add_error(
                    "primary_domain",
                    f"{exc} The directory ID you supplied has been kept, but confirm "
                    f"it with the customer before running collection.",
                )
            return cleaned
        except DiscoveryUnavailable as exc:
            if not supplied:
                self.add_error(
                    "tenant_id",
                    f"{exc} Enter the directory ID to continue without the lookup.",
                )
            return cleaned

        if not supplied:
            cleaned["tenant_id"] = discovered
            self.discovered_tenant_id = discovered
        elif supplied != discovered:
            # Two sources disagree. Refusing here is the whole point: a wrong
            # tenant produces a complete, confident report about somebody else.
            self.add_error(
                "tenant_id",
                f"{domain} belongs to tenant {discovered}, not {supplied}. One of these "
                f"is wrong. Leave this field blank to use the resolved value.",
            )
        return cleaned


class CustomerContactForm(FluentFormMixin, forms.ModelForm):
    class Meta:
        model = CustomerContact
        fields = [
            "full_name",
            "email",
            "job_title",
            "phone",
            "is_primary",
            "receives_reports",
        ]
