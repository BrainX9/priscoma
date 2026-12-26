"""Formulare für persönliche Vertragsberichte."""

from django import forms
from django.utils.translation import gettext_lazy as _

from web.models import AIConfiguration

from .models import ContractReportSubscription


class ContractReportSubscriptionForm(forms.ModelForm):
    ai_configuration = forms.ModelChoiceField(
        queryset=AIConfiguration.objects.none(), required=False,
        label=_("AI profile for report summaries"),
        empty_label=_("Use the default AI profile"),
    )

    class Meta:
        model = ContractReportSubscription
        fields = ("enabled", "ai_configuration", "lookahead_days", "weekday")
        widgets = {
            "enabled": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "lookahead_days": forms.NumberInput(attrs={"min": 1, "max": 365, "class": "form-control"}),
            "weekday": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["ai_configuration"].queryset = AIConfiguration.objects.filter(
            kind=AIConfiguration.Kind.LLM,
        ).order_by("name")
        self.fields["ai_configuration"].widget.attrs["class"] = "form-select"

    def clean_enabled(self):
        enabled = self.cleaned_data["enabled"]
        if enabled and not self.instance.user.email:
            raise forms.ValidationError(_("Add an email address to your account before subscribing."))
        return enabled

    def save(self, commit=True):
        subscription = super().save(commit=False)
        profile = self.cleaned_data.get("ai_configuration")
        subscription.profile_was_selected = profile is not None
        subscription.profile_name = profile.name if profile else ""
        if commit:
            subscription.save()
            self.save_m2m()
        return subscription
