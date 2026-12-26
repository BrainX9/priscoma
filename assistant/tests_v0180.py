"""Tests for multi-document uploads in chat (0.18.0)."""

import tempfile

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from contracts.testing import env_settings

from .models import Attachment, Conversation
from .agent import add_user_message
from .views import MAX_CHAT_FILES, MAX_CHAT_TOTAL_SIZE, MessageForm


class MultiDocumentChatTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("multi-upload")
        self.media_dir = tempfile.TemporaryDirectory()
        self.media_settings = override_settings(MEDIA_ROOT=self.media_dir.name)
        self.media_settings.enable()
        self.addCleanup(self.media_settings.disable)
        self.addCleanup(self.media_dir.cleanup)

    def test_form_accepts_multiple_valid_text_files(self):
        with env_settings(AI_ENABLED=True):
            form = MessageForm({"text": "Review these"}, {"file": [
                SimpleUploadedFile("first.txt", b"First document", content_type="text/plain"),
                SimpleUploadedFile("second.txt", b"Second document", content_type="text/plain"),
            ]})
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual([upload.name for upload in form.cleaned_data["file"]], ["first.txt", "second.txt"])

    def test_form_enforces_file_count_and_combined_upload_limit(self):
        files = [SimpleUploadedFile(f"{index}.txt", b"x", content_type="text/plain") for index in range(MAX_CHAT_FILES + 1)]
        form = MessageForm({"text": "Review these"}, {"file": files})
        self.assertFalse(form.is_valid())
        self.assertIn("file", form.errors)
        too_large = SimpleUploadedFile("large.txt", b"x" * (MAX_CHAT_TOTAL_SIZE + 1), content_type="text/plain")
        form = MessageForm({"text": "Review this"}, {"file": [too_large]})
        self.assertFalse(form.is_valid())

    def test_message_keeps_each_upload_attached_to_one_user_message(self):
        conversation = Conversation.objects.create(user=self.user, title="", toolset="documents")
        uploads = [
            SimpleUploadedFile("one.txt", b"One", content_type="text/plain"),
            SimpleUploadedFile("two.txt", b"Two", content_type="text/plain"),
        ]
        message = add_user_message(conversation, "Review these", uploads)
        self.assertEqual(message.attachments.count(), 2)
        self.assertEqual(list(message.attachments.values_list("original_name", flat=True)), ["one.txt", "two.txt"])
        self.assertEqual(Attachment.objects.filter(conversation=conversation).count(), 2)
