"""Inbox access, upload validation and API-key tests for 0.19.0."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils import translation

from contracts.models import Category, Contract, InboxDocument, Provider
from . import inbox_keys
from .models import InboxApiKey


class InboxApiKeyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("inbox-owner")
        self.other = User.objects.create_user("inbox-other")

    def test_key_is_shown_once_stored_as_hash_and_can_be_revoked(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("inbox_api_key_create"), {"name": "Scanner"})
        self.assertEqual(response.status_code, 302)
        key = InboxApiKey.objects.get(user=self.user)
        token = self.client.session["inbox_api_key_once"]
        self.assertNotEqual(key.token_hash, token)
        self.assertEqual(len(key.token_hash), 64)
        self.assertEqual(inbox_keys.authenticate_token(token), self.user)
        page = self.client.get(reverse("preferences"))
        self.assertContains(page, token)
        self.assertNotIn("inbox_api_key_once", self.client.session)
        self.assertEqual(self.client.get(reverse("preferences")).content.count(token.encode()), 0)
        self.client.post(reverse("inbox_api_key_revoke", args=[key.pk]))
        self.assertIsNone(inbox_keys.authenticate_token(token))

    def test_key_is_bound_to_owner_and_upload_rejects_office_and_missing_auth(self):
        _key, token = inbox_keys.create_key(self.user, "Scanner")
        url = reverse("inbox_api_upload")
        missing_auth = self.client.post(url, {})
        self.assertEqual(missing_auth.status_code, 401)
        self.assertEqual(inbox_keys.authenticate_token(token), self.user)
        office = SimpleUploadedFile("contract.docx", b"PK\x03\x04not-a-supported-file")
        rejected = self.client.post(url, {"file": office}, HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(rejected.status_code, 400)
        self.assertFalse(InboxDocument.objects.exists())

    @override_settings(MEDIA_ROOT="/tmp/priscoma-test-inbox-api")
    def test_api_upload_is_user_scoped_and_duplicate_is_reported(self):
        _key, token = inbox_keys.create_key(self.user, "Scanner")
        url = reverse("inbox_api_upload")
        payload = b"%PDF-1.7\nminimal test document"
        uploaded = SimpleUploadedFile("contract.pdf", payload, content_type="application/pdf")
        created = self.client.post(url, {"file": uploaded}, HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(created.status_code, 201)
        item = InboxDocument.objects.get(pk=created.json()["id"])
        self.assertEqual(item.owner, self.user)
        duplicate = self.client.post(
            url, {"file": SimpleUploadedFile("copy.pdf", payload, content_type="application/pdf")},
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json()["document_id"], item.pk)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("inbox_detail", args=[item.pk])).status_code, 404)


class InboxViewsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("inbox-ui")
        self.other = User.objects.create_user("inbox-ui-other")
        self.provider = Provider.objects.create(owner=self.user, name="Provider")
        self.category = Category.objects.create(owner=self.user, name="Category")
        self.contract = Contract.objects.create(
            owner=self.user, name="Contract", provider=self.provider, category=self.category,
        )
        self.client.force_login(self.user)

    @override_settings(MEDIA_ROOT="/tmp/priscoma-test-inbox-ui")
    def test_manual_upload_and_assignment_preserve_document_and_acl(self):
        uploaded = SimpleUploadedFile("contract.pdf", b"%PDF-1.7\ntest", content_type="application/pdf")
        response = self.client.post(reverse("inbox_upload"), {"file": uploaded})
        item = InboxDocument.objects.get()
        self.assertEqual(response.status_code, 302)
        assigned = self.client.post(reverse("inbox_assign", args=[item.pk]), {"contract": self.contract.pk})
        item.refresh_from_db()
        self.assertEqual(assigned.status_code, 302)
        self.assertEqual(item.status, InboxDocument.Status.ASSIGNED)
        self.assertEqual(item.document.contract, self.contract)
        self.assertFalse(item.file)
        self.assertEqual(item.document.created_by, self.user)

    def test_cannot_read_or_revoke_another_users_inbox_or_key(self):
        item = InboxDocument.objects.create(
            owner=self.other, file="inbox/private/file.pdf", original_name="file.pdf", sha256="a" * 64,
        )
        key, _token = inbox_keys.create_key(self.other, "Other")
        self.assertEqual(self.client.get(reverse("inbox_file", args=[item.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("inbox_api_key_revoke", args=[key.pk])).status_code, 404)

    def test_stale_analysis_page_offers_a_restart(self):
        item = InboxDocument.objects.create(
            owner=self.user, file="inbox/private/file.pdf", original_name="file.pdf", sha256="d" * 64,
            status=InboxDocument.Status.ANALYZING,
            analysis_started_at=timezone.now() - timedelta(minutes=31),
        )
        from assistant.config import AIConfig

        with patch("assistant.config.current", return_value=AIConfig(
            enabled=True, provider="openai", model="test-model", base_url="", api_key="",
        )):
            with translation.override("en"):
                response = self.client.get(reverse("inbox_detail", args=[item.pk]))
        self.assertContains(response, "This analysis has been running for more than 30 minutes.")
        self.assertContains(response, "Analyze again")
