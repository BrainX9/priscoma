"""Formulare für die Dokumenten-Inbox und ihre API-Schlüssel."""

from django import forms

from contracts import permissions as perms
from contracts.documents import validate_inbox_file
from contracts.models import Contract, InboxDocument
from django.utils.translation import gettext_lazy as _


class InboxUploadForm(forms.ModelForm):
    class Meta:
        model = InboxDocument
        fields = ("file",)

    def __init__(self, *args, owner, **kwargs):
        super().__init__(*args, **kwargs)
        self.owner = owner
        self.fields["file"].required = True
        self.fields["file"].widget.attrs.update({
            "class": "form-control", "accept": ".pdf,.jpg,.jpeg,.png,.webp,.txt,.eml",
        })

    def clean_file(self):
        upload = self.cleaned_data["file"]
        validate_inbox_file(upload)
        return upload

    def save(self, commit=True):
        item = super().save(commit=False)
        item.owner = self.owner
        item.original_name = item.file.name[:255]
        if commit:
            from contracts.inbox import file_sha256

            item.sha256 = file_sha256(item.file)
            item.save()
        return item


class InboxAssignmentForm(forms.Form):
    contract = forms.ModelChoiceField(
        queryset=Contract.objects.none(), label=_("Contract"),
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["contract"].queryset = perms.editable_by(user, Contract.objects.all()).order_by("name")


class InboxApiKeyForm(forms.Form):
    name = forms.CharField(
        label=_("Key name"), max_length=80,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "off"}),
    )

    def clean_name(self):
        value = self.cleaned_data["name"].strip()
        if not value:
            raise forms.ValidationError(_("Enter a name for the API key."))
        return value
