"""Form styling shared across the console.

Django renders widgets with no classes, so every form needs the Fluent classes
applied. Doing it in one mixin rather than per-widget keeps the styling out of
each form's field declarations and means a change to the design system is a
single edit.
"""

from django import forms

#: Widgets that must not receive the text-input styling.
_UNSTYLED = (
    forms.CheckboxInput,
    forms.RadioSelect,
    forms.CheckboxSelectMultiple,
    forms.FileInput,
    forms.ClearableFileInput,
)


class FluentFormMixin:
    """Applies console styling and useful HTML semantics to every field."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            widget = field.widget

            if isinstance(widget, _UNSTYLED):
                if isinstance(widget, forms.CheckboxInput):
                    widget.attrs.setdefault(
                        "class",
                        "h-4 w-4 rounded border-neutral-grey82 text-brand-80 focus:ring-brand-80",
                    )
                continue

            existing = widget.attrs.get("class", "")
            widget.attrs["class"] = f"{existing} field".strip()

            # Let the browser do the obvious work rather than waiting for a
            # round trip to report a missing or malformed value.
            if field.required:
                widget.attrs.setdefault("required", "required")
            if isinstance(widget, forms.EmailInput):
                widget.attrs.setdefault("autocomplete", "email")
            if isinstance(widget, forms.Textarea):
                widget.attrs.setdefault("rows", 3)

            if not widget.attrs.get("placeholder") and isinstance(
                widget, forms.TextInput | forms.EmailInput | forms.URLInput
            ):
                widget.attrs["placeholder"] = field.label or name.replace("_", " ").title()
