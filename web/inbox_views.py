"""Benutzerspezifische Inbox-Ansichten und manuelle Übernahme von Vorschlägen."""

from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.utils.translation import gettext_lazy as _
from django.views import View

from contracts import documents, permissions as perms
from contracts.inbox import InboxBusy, assign_to_contract, duplicate_for, file_sha256
from contracts.models import Contract, CostEntry, InboxDocument, InboxSuggestion
from . import inbox_keys
from .inbox_forms import InboxApiKeyForm, InboxAssignmentForm, InboxUploadForm
from .models import InboxApiKey


def owned_inbox_item(user, pk):
    item = InboxDocument.objects.filter(owner=user).filter(pk=pk).first()
    if item is None:
        raise Http404
    return item


class InboxListView(LoginRequiredMixin, View):
    def get(self, request):
        return render(request, "web/inbox/list.html", {
            "items": InboxDocument.objects.filter(owner=request.user).select_related("document__contract")[:100],
        })


class InboxUploadView(LoginRequiredMixin, View):
    template_name = "web/inbox/upload.html"

    def get(self, request):
        return render(request, self.template_name, {"form": InboxUploadForm(owner=request.user)})

    def post(self, request):
        form = InboxUploadForm(request.POST, request.FILES, owner=request.user)
        duplicate = None
        if form.is_valid():
            digest = file_sha256(form.cleaned_data["file"])
            duplicate = duplicate_for(request.user, digest)
            if duplicate:
                form.add_error("file", _("An identical document is already in your inbox."))
            else:
                item = form.save()
                messages.success(request, _("The document was added to the inbox."))
                return redirect("inbox_detail", pk=item.pk)
        return render(request, self.template_name, {"form": form, "duplicate": duplicate})


class InboxDetailView(LoginRequiredMixin, View):
    def get(self, request, pk):
        item = owned_inbox_item(request.user, pk)
        from assistant import config
        from assistant.inbox_analysis import analysis_is_stale

        ai = config.current()
        suggestion_rows = [
            {"suggestion": suggestion,
             "can_accept": (suggestion.contract_id is None or perms.can_change(request.user, suggestion.contract))}
            for suggestion in item.suggestions.select_related("contract", "contract__provider").all()
        ]
        return render(request, "web/inbox/detail.html", {
            "item": item,
            "suggestions": suggestion_rows,
            "assignment_form": InboxAssignmentForm(user=request.user),
            "ai_available": ai.enabled and bool(ai.model),
            "ai_provider": ai.provider,
            "ai_model": ai.model,
            "analysis_stale": analysis_is_stale(item),
            "can_create_contract": request.user.has_perm("contracts.add_contract"),
        })


class InboxFileView(LoginRequiredMixin, View):
    def get(self, request, pk):
        item = owned_inbox_item(request.user, pk)
        if item.status == InboxDocument.Status.ASSIGNED and item.document_id and item.document.file:
            name = item.document.file.name.removeprefix(f"{documents.DOCUMENT_DIR}/")
            return redirect("document_file", name=name)
        if not item.file:
            raise Http404
        try:
            file = item.file.open("rb")
        except FileNotFoundError:
            raise Http404
        inline = documents.is_inline(item.file.name)
        response = FileResponse(
            file, content_type=documents.content_type(item.file.name),
            as_attachment=not inline, filename=item.original_name,
        )
        if inline and documents.extension(item.file.name) != "pdf":
            response["Content-Security-Policy"] = "sandbox"
        response["X-Content-Type-Options"] = "nosniff"
        patch_cache_control(response, private=True, no_cache=True)
        return response


class InboxDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk):
        item = owned_inbox_item(request.user, pk)
        if item.status == InboxDocument.Status.ANALYZING:
            messages.error(request, _("Wait until the analysis finishes before deleting this document."))
        else:
            item.delete()
            messages.success(request, _("The inbox document was deleted."))
        return redirect("inbox_list")


class InboxAnalyzeView(LoginRequiredMixin, View):
    def post(self, request, pk):
        from assistant.inbox_analysis import start_analysis

        item = owned_inbox_item(request.user, pk)
        run_id = start_analysis(item, request.user)
        if run_id is None:
            messages.error(request, _("The document could not be queued for analysis. Check the AI configuration or document status."))
        else:
            messages.success(request, _("The document analysis is running."))
        return redirect("inbox_detail", pk=item.pk)


class InboxAssignView(LoginRequiredMixin, View):
    def post(self, request, pk):
        item = owned_inbox_item(request.user, pk)
        form = InboxAssignmentForm(request.POST, user=request.user)
        if not form.is_valid():
            messages.error(request, _("Choose a contract you can edit."))
            return redirect("inbox_detail", pk=item.pk)
        try:
            document = assign_to_contract(item, request.user, form.cleaned_data["contract"])
        except InboxBusy:
            messages.error(request, _("This inbox document is already being processed or assigned."))
            return redirect("inbox_detail", pk=item.pk)
        messages.success(request, _("The document was attached to the contract."))
        return redirect("contract_detail", pk=document.contract_id)


class InboxSuggestionDecisionView(LoginRequiredMixin, View):
    def post(self, request, item_pk, pk, decision):
        if decision not in ("accept", "reject"):
            raise Http404
        # Lock both rows and bind both levels to the user to prevent IDOR and
        # double-accept races (especially duplicate cost entries).
        with transaction.atomic():
            item = get_object_or_404(
                InboxDocument.objects.select_for_update(), pk=item_pk, owner=request.user,
            )
            suggestion = get_object_or_404(
                InboxSuggestion.objects.select_for_update(),
                pk=pk, inbox_document=item, status=InboxSuggestion.Status.PENDING,
            )
            if decision == "reject":
                suggestion.status = InboxSuggestion.Status.REJECTED
                suggestion.decided_at = timezone.now()
                suggestion.save(update_fields=["status", "decided_at"])
                messages.success(request, _("The suggestion was rejected."))
                return redirect("inbox_detail", pk=item.pk)

            if suggestion.kind == InboxSuggestion.Kind.CREATE_CONTRACT:
                if item.status != InboxDocument.Status.ANALYZED:
                    raise Http404
                if not request.user.has_perm("contracts.add_contract"):
                    raise PermissionDenied
                return redirect(f"{reverse('contract_create')}?inbox_suggestion={suggestion.pk}")
            if item.status != InboxDocument.Status.ANALYZED:
                raise Http404
            try:
                if suggestion.kind == InboxSuggestion.Kind.MATCH:
                    if suggestion.contract is None:
                        raise Http404
                    document = assign_to_contract(item, request.user, suggestion.contract)
                elif suggestion.kind == InboxSuggestion.Kind.CONTRACT_FIELD:
                    _apply_contract_suggestion(suggestion, request.user)
                    document = None
                else:
                    raise Http404
            except InboxBusy:
                messages.error(request, _("This inbox document is already being processed or assigned."))
                return redirect("inbox_detail", pk=item.pk)
            except (ValidationError, ValueError, InvalidOperation):
                suggestion.status = InboxSuggestion.Status.FAILED
                suggestion.decided_at = timezone.now()
                suggestion.save(update_fields=["status", "decided_at"])
                messages.error(request, _("The suggested change is no longer valid. Review the contract and try again."))
                return redirect("inbox_detail", pk=item.pk)

            suggestion.status = InboxSuggestion.Status.ACCEPTED
            suggestion.decided_at = timezone.now()
            suggestion.save(update_fields=["status", "decided_at"])
        messages.success(request, _("The suggestion was accepted."))
        if suggestion.kind == InboxSuggestion.Kind.MATCH:
            return redirect("contract_detail", pk=document.contract_id)
        return redirect("inbox_detail", pk=item.pk)


def _apply_contract_suggestion(suggestion, user):
    with transaction.atomic():
        suggestion = InboxSuggestion.objects.select_for_update().get(
            pk=suggestion.pk, status=InboxSuggestion.Status.PENDING,
        )
        contract = Contract.objects.select_for_update().get(pk=suggestion.contract_id)
        if not perms.can_change(user, contract):
            raise PermissionDenied
        if suggestion.inbox_document.status in (InboxDocument.Status.ANALYZING, InboxDocument.Status.ASSIGNED):
            raise InboxBusy
        value = suggestion.data.get("value")
        field_name = suggestion.field_name
        if field_name == "cost_entry":
            data = suggestion.data
            # A user may retry an old suggestion after editing the contract;
            # only add a cost when the source cost snapshot is still current.
            current = contract.current_cost_entry
            current_value = None if current is None else {
                "amount": str(current.amount), "payment_interval": current.payment_interval,
                "valid_from": current.valid_from.isoformat(),
            }
            if json_value(current_value) != suggestion.previous_value:
                raise ValidationError(_("The contract costs changed after this suggestion was created."))
            entry = CostEntry(
                contract=contract, amount=Decimal(str(data["amount"])),
                payment_interval=data["payment_interval"], valid_from=date.fromisoformat(str(data["valid_from"])),
            )
            entry.full_clean()
            entry.save()
            return
        if field_name == "start_date":
            value = date.fromisoformat(str(value)) if value else None
        elif field_name in {"term_value", "notice_value", "renewal_value"}:
            value = int(value) if value not in (None, "") else None
        elif field_name not in {
            "contract_number", "term_unit", "notice_unit", "renewal_unit",
        }:
            raise ValidationError(_("Unsupported contract field."))
        current_value = getattr(contract, field_name)
        if field_name == "start_date" and current_value:
            current_value = current_value.isoformat()
        if json_value(current_value) != suggestion.previous_value:
            raise ValidationError(_("The contract changed after this suggestion was created."))
        setattr(contract, field_name, value)
        contract.full_clean()
        contract.save(update_fields=[field_name])


def json_value(value):
    import json

    return json.dumps(value, ensure_ascii=False)


class InboxApiKeyCreateView(LoginRequiredMixin, View):
    def post(self, request):
        form = InboxApiKeyForm(request.POST)
        if not form.is_valid():
            messages.error(request, _("Enter a name for the API key."))
            return redirect("preferences")
        if InboxApiKey.objects.filter(user=request.user, revoked_at__isnull=True).count() >= 20:
            messages.error(request, _("You can have at most 20 active API keys."))
            return redirect("preferences")
        _key, token = inbox_keys.create_key(request.user, form.cleaned_data["name"])
        request.session["inbox_api_key_once"] = token
        request.session["inbox_api_key_name_once"] = form.cleaned_data["name"]
        return redirect("preferences")


class InboxApiKeyRevokeView(LoginRequiredMixin, View):
    def post(self, request, pk):
        key = get_object_or_404(InboxApiKey, pk=pk, user=request.user, revoked_at__isnull=True)
        key.revoked_at = timezone.now()
        key.save(update_fields=["revoked_at"])
        messages.success(request, _("The API key was revoked."))
        return redirect("preferences")
