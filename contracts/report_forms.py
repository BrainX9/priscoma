"""Formulare für persönliche Vertragsberichte."""

from django import forms
from django.utils.translation import gettext_lazy as _

from web.models import AIConfiguration

from .models import ContractReportSubscription
from .reports import DEFAULT_REPORT_PROMPT


class ContractReportSubscriptionForm(forms.ModelForm):
    summary_prompt = forms.CharField(
        label=_("AI report prompt"), max_length=4000, required=False,
        help_text=_("Personal instructions for the AI summary. Leave empty to use the default."),
        widget=forms.Textarea(attrs={"rows": 5, "class": "form-control"}),
    )

    ai_configuration = forms.ModelChoiceField(
        queryset=AIConfiguration.objects.none(), required=False,
        label=_("AI profile for report summaries"),
        empty_label=_("Use the default AI profile"),
    )

    class Meta:
        model = ContractReportSubscription
        fields = ("enabled", "ai_configuration", "lookahead_days", "weekday", "summary_prompt")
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
        if not self.instance.summary_prompt:
            self.initial["summary_prompt"] = DEFAULT_REPORT_PROMPT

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
