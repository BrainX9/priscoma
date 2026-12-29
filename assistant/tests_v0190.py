"""Inbox analysis tests: AI output is a proposal, never an automatic edit."""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from assistant.config import AIConfig
from assistant.inbox_analysis import analysis_is_stale, analyze_inbox_document, start_analysis
from contracts.models import Category, Contract, InboxDocument, InboxSuggestion, Provider


class InboxAnalysisTests(TestCase):
    @override_settings(MEDIA_ROOT="/tmp/priscoma-test-inbox-analysis-stale")
    def test_stale_analysis_can_be_restarted_but_a_recent_run_cannot(self):
        user = User.objects.create_user("stale-analysis-owner")
        item = InboxDocument.objects.create(
            owner=user, file=SimpleUploadedFile("terms.txt", b"Terms"),
            original_name="terms.txt", sha256="c" * 64, status=InboxDocument.Status.ANALYZING,
            analysis_run_id="00000000-0000-0000-0000-000000000001",
            analysis_started_at=timezone.now() - timedelta(minutes=31),
        )
        self.assertTrue(analysis_is_stale(item))
        with patch("assistant.tasks.queue_inbox_analysis") as queue:
            run_id = start_analysis(item, user)
            self.assertIsNotNone(run_id)
            queue.assert_called_once_with(item.pk, str(run_id))
        item.refresh_from_db()
        self.assertEqual(str(item.analysis_run_id), str(run_id))
        self.assertEqual(item.status, InboxDocument.Status.ANALYZING)
        self.assertFalse(analysis_is_stale(item))
        with patch("assistant.tasks.queue_inbox_analysis") as queue:
            self.assertIsNone(start_analysis(item, user))
            queue.assert_not_called()

    @override_settings(MEDIA_ROOT="/tmp/priscoma-test-inbox-analysis")
    def test_analysis_creates_reviewable_suggestions_and_only_changes_contract_after_acceptance(self):
        user = User.objects.create_user("analysis-owner")
        provider = Provider.objects.create(owner=user, name="Provider")
        category = Category.objects.create(owner=user, name="Category")
        contract = Contract.objects.create(owner=user, name="Example", provider=provider, category=category)
        item = InboxDocument.objects.create(
            owner=user, file=SimpleUploadedFile("terms.txt", b"Terms start January 1, 2027"),
            original_name="terms.txt", sha256="b" * 64,
        )
        reply = json.dumps({"matches": [], "changes": [{
            "contract_id": contract.pk, "field": "start_date", "value": "2027-01-01",
            "valid_from": None, "confidence": 0.9, "evidence": "start January 1, 2027",
        }], "new_contract": None})
        with patch("assistant.tasks.queue_inbox_analysis"), \
             patch("assistant.config.current", return_value=AIConfig(
                 enabled=True, provider="openai", model="test", base_url="", api_key="",
             )), \
             patch("assistant.extraction.extract", return_value=("Terms start January 1, 2027", "text")), \
             patch("assistant.providers.get_provider") as get_provider:
            get_provider.return_value.complete.return_value = SimpleNamespace(text=reply)
            run_id = start_analysis(item, user)
            self.assertIsNotNone(run_id)
            self.assertEqual(analyze_inbox_document(item.pk, str(run_id)), "analyzed")

        contract.refresh_from_db()
        item.refresh_from_db()
        suggestion = InboxSuggestion.objects.get(inbox_document=item)
        self.assertEqual(item.status, InboxDocument.Status.ANALYZED)
        self.assertIsNone(contract.start_date)
        self.assertEqual(suggestion.status, InboxSuggestion.Status.PENDING)
        self.client.force_login(user)
        response = self.client.post(reverse(
            "inbox_suggestion_decision", args=[item.pk, suggestion.pk, "accept"],
        ))
        self.assertEqual(response.status_code, 302)
        contract.refresh_from_db()
        suggestion.refresh_from_db()
        self.assertEqual(contract.start_date.isoformat(), "2027-01-01")
        self.assertEqual(suggestion.status, InboxSuggestion.Status.ACCEPTED)
        self.assertEqual(self.client.post(reverse(
            "inbox_suggestion_decision", args=[item.pk, suggestion.pk, "accept"],
        )).status_code, 404)

    def test_ai_cannot_propose_changes_to_contracts_outside_the_visible_candidate_set(self):
        from assistant.inbox_analysis import _parse_result

        parsed = _parse_result(json.dumps({
            "matches": [{"contract_id": 999, "confidence": 1, "reason": "private"}],
            "changes": [{"contract_id": 999, "field": "contract_number", "value": "stolen",
                         "confidence": 1, "evidence": "private"}],
            "new_contract": None,
        }), {1, 2})
        self.assertEqual(parsed["matches"], [])
        self.assertEqual(parsed["changes"], [])
