from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from assistant import config
from assistant.providers import OpenAIProvider, _error_text
from .models import AIConfiguration


class AIProfileRuntimeOptionsTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("admin017", "admin@example.test", "password")
        self.user = User.objects.create_user("user017", password="password")
        self.client.force_login(self.admin)

    def test_profile_timeout_and_thinking_are_used_for_llm_and_document_ai(self):
        llm = AIConfiguration.objects.create(
            name="Ollama chat", kind="llm", provider="ollama", model="qwen3:8b",
            timeout_seconds=45, thinking_off=True,
        )
        reader = AIConfiguration.objects.create(
            name="Ollama vision", kind="document", provider="ollama", model="qwen3-vl:8b",
            timeout_seconds=90, thinking_off=True, is_default=True,
        )
        ai = config.for_profile(llm)
        self.assertEqual((ai.timeout, ai.thinking_off), (45, True))
        self.assertEqual((ai.reader.timeout, ai.reader.thinking_off), (90, True))

    def test_blank_timeout_uses_legacy_ai_timeout(self):
        profile = AIConfiguration.objects.create(name="Legacy", kind="llm", provider="openai", model="gpt-test")
        with patch("assistant.config.settings.AI_TIMEOUT", 137):
            self.assertEqual(config.for_profile(profile).timeout, 137)

    def test_large_legacy_timeout_remains_usable_in_admin_form(self):
        from django.test import override_settings
        from .manage_forms import AIConfigurationForm

        profile = AIConfiguration.objects.create(name="Large legacy", kind="llm", provider="openai", model="gpt-test")
        with override_settings(AI_TIMEOUT=400):
            form = AIConfigurationForm(instance=profile)
            self.assertIsNone(form["timeout_seconds"].value())
            self.assertTrue(form.is_bound is False)

    def test_ollama_thinking_off_is_sent_as_compatibility_parameter(self):
        provider = OpenAIProvider(SimpleNamespace(provider="ollama", model="qwen3:8b", api_key="",
            base_url="http://localhost:11434/v1", timeout=30, max_retries=0, thinking_off=True))
        message = SimpleNamespace(content="ok", tool_calls=[])
        with patch.object(provider.client.chat.completions, "create", return_value=SimpleNamespace(
                choices=[SimpleNamespace(message=message)])) as create:
            self.assertEqual(provider.complete("rules", [], [], allow_tools=False).text, "ok")
        self.assertEqual(create.call_args.kwargs["reasoning_effort"], "none")

    def test_non_ollama_does_not_send_thinking_parameter(self):
        provider = OpenAIProvider(SimpleNamespace(provider="openai", model="gpt-test", api_key="",
            base_url="https://api.example.test/v1", timeout=30, max_retries=0, thinking_off=True))
        message = SimpleNamespace(content="ok", tool_calls=[])
        with patch.object(provider.client.chat.completions, "create", return_value=SimpleNamespace(
                choices=[SimpleNamespace(message=message)])) as create:
            provider.complete("rules", [], [], allow_tools=False)
        self.assertNotIn("reasoning_effort", create.call_args.kwargs)

    def test_timeout_and_authentication_errors_are_distinguished(self):
        timeout = type("APITimeoutError", (Exception,), {})()
        auth = type("AuthenticationError", (Exception,), {})()
        self.assertIn("Zeitüberschreitung", _error_text(timeout))
        self.assertIn("Zugangsdaten", _error_text(auth))

    def test_document_ai_provider_uses_profile_timeout_and_thinking_option(self):
        from assistant.vision import transcribe

        message = SimpleNamespace(content="recognized")
        calls = []
        def create(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch("openai.OpenAI", return_value=client) as sdk:
            result = transcribe(b"image", SimpleNamespace(provider="ollama", model="vision", api_key="",
                base_url="http://localhost:11434/v1", timeout=74, max_retries=0, kind="vision", thinking_off=True))
        self.assertEqual(result, "recognized")
        self.assertEqual(sdk.call_args.kwargs["timeout"], 74)
        self.assertEqual(calls[0]["reasoning_effort"], "none")

    def test_profile_form_validates_timeout_and_thinking_provider(self):
        response = self.client.post(reverse("manage_ai"), {
            "action": "save_profile", "name": "Too long", "kind": "llm", "provider": "openai",
            "model": "gpt-test", "base_url": "", "api_key": "", "timeout_seconds": "281",
            "is_default": "on",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(AIConfiguration.objects.filter(name="Too long").exists())
        valid = self.client.post(reverse("manage_ai"), {
            "action": "save_profile", "name": "Ollama", "kind": "llm", "provider": "ollama",
            "model": "qwen3:8b", "reader_kind": "vision", "base_url": "", "api_key": "", "timeout_seconds": "40",
            "thinking_off": "on", "is_default": "on",
        })
        self.assertEqual(valid.status_code, 302, response.context["profile_form"].errors)
        profile = AIConfiguration.objects.get(name="Ollama")
        self.assertEqual((profile.timeout_seconds, profile.thinking_off), (40, True))

    def test_model_discovery_is_superuser_only_and_returns_catalog_ids(self):
        self.client.force_login(self.user)
        denied = self.client.post(reverse("manage_ai"), {"action": "fetch_models", "provider": "ollama"})
        self.assertEqual(denied.status_code, 403)
        self.client.force_login(self.admin)
        with patch("openai.OpenAI") as sdk:
            sdk.return_value.models.list.return_value = [SimpleNamespace(id="qwen3:8b")]
            response = self.client.post(reverse("manage_ai"), {"action": "fetch_models", "provider": "ollama",
                "base_url": "http://ollama.internal:11434/v1", "api_key": "secret"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"models": ["qwen3:8b"]})
        self.assertNotIn("secret", response.content.decode())

    def test_model_discovery_errors_are_sanitized(self):
        with patch("openai.OpenAI", side_effect=RuntimeError("Authorization: secret-token")):
            response = self.client.post(reverse("manage_ai"), {"action": "fetch_models", "provider": "ollama",
                "base_url": "http://ollama.internal:11434/v1", "api_key": "secret-token"})
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("secret-token", response.content.decode())

    def test_model_discovery_rejects_non_http_targets_without_connecting(self):
        with patch("openai.OpenAI") as sdk:
            response = self.client.post(reverse("manage_ai"), {"action": "fetch_models", "provider": "ollama",
                "base_url": "file:///etc/passwd", "api_key": ""})
        self.assertEqual(response.status_code, 502)
        sdk.assert_not_called()

    def test_legacy_notice_is_superuser_view_only(self):
        from django.test import override_settings
        with override_settings(PRISCOMA_LEGACY_IMAGE=True):
            page = self.client.get(reverse("manage_system"))
            self.assertContains(page, "Diese Installation verwendet das alte Contracts-Manager-Image")
            self.client.force_login(self.user)
            self.assertEqual(self.client.get(reverse("manage_system")).status_code, 403)
