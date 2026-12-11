"""
Anbindung der Sprachmodelle (Version 0.8a).

Eine gemeinsame Schnittstelle für zwei Arten von Anbietern:

- ``OpenAIProvider``: OpenAI und alle OpenAI-kompatiblen Anbieter (IONOS AI
  Model Hub, Mistral) über ``AI_BASE_URL``; Ollama (Anbieter "ollama") mit
  Standardadresse ``assistant.config.OLLAMA_DEFAULT_URL``
- ``AnthropicProvider``: Claude

Nachrichten kommen anbieterneutral herein::

    {"role": "user", "content": "..."}
    {"role": "assistant", "content": "...", "tool_calls": [{"id", "name", "arguments"}]}
    {"role": "tool", "tool_call_id": "...", "name": "...", "content": "..."}

Werkzeuge werden als ``{"name", "description", "parameters"}`` (JSON-Schema)
übergeben. Anbieter, Modell, Adresse und Schlüssel kommen aus
``assistant.config`` (Verwaltung vor .env, seit 0.3.0).
"""

import json
from dataclasses import dataclass, field

from django.conf import settings
from django.utils.translation import gettext as _

from .config import current


class ProviderError(Exception):
    """
    Fehler beim Anbieter (Verbindung, Zugangsdaten, Kontingent). Die
    Meldung wird dem Benutzer angezeigt und enthält keine Zugangsdaten.
    """


class RefusalError(ProviderError):
    """
    Das Modell hat die Anfrage aus Sicherheitsgründen abgelehnt
    (stop_reason "refusal"); ``category`` nennt den Grund, falls bekannt.
    """

    def __init__(self, category=None):
        self.category = category
        super().__init__(f"refusal: {category}" if category else "refusal")


@dataclass
class Reply:
    text: str = ""
    tool_calls: list = field(default_factory=list)
    # Antwort im Originalformat des Anbieters, unverändert zurückzugeben
    provider: str = ""
    raw: list = field(default_factory=list)


def _block_value(block, key):
    return block.get(key) if isinstance(block, dict) else getattr(block, key, None)


def message_text(content):
    """
    Text einer Antwort über die OpenAI-Schnittstelle. Modelle mit
    Denkschritten (z. B. Magistral bei Mistral) liefern statt eines Textes
    eine Liste aus Bausteinen ("thinking", "text"); übernommen werden nur
    die Textbausteine (Version 0.9.2).
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, (list, tuple)):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif _block_value(block, "type") == "text" and isinstance(_block_value(block, "text"), str):
                parts.append(_block_value(block, "text"))
        return "".join(parts)
    return str(content)


def _parse_arguments(raw):
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


class OpenAIProvider:
    def __init__(self, config=None):
        from openai import OpenAI

        self.config = config = config or current()
        self.client = OpenAI(
            api_key=config.api_key or "none",
            base_url=config.base_url or None,
            timeout=config.timeout,
            max_retries=config.max_retries,
        )
        self.model = config.model

    @staticmethod
    def convert_messages(system, messages, mistral=False):
        """
        Anbieterneutrale Nachrichten im OpenAI-Format. Mistral (0.8.0) möchte
        bei Werkzeug-Ergebnissen den Namen des Werkzeugs und bei Antworten
        mit Werkzeugaufrufen einen Text statt null.
        """
        result = [{"role": "system", "content": system}]
        for message in messages:
            if message["role"] == "assistant":
                entry = {"role": "assistant", "content": message.get("content") or ("" if mistral else None)}
                if message.get("tool_calls"):
                    entry["tool_calls"] = [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": {"name": call["name"], "arguments": json.dumps(call["arguments"])},
                        }
                        for call in message["tool_calls"]
                    ]
                result.append(entry)
            elif message["role"] == "tool":
                entry = {"role": "tool", "tool_call_id": message["tool_call_id"], "content": message["content"]}
                if mistral and message.get("name"):
                    entry["name"] = message["name"]
                result.append(entry)
            else:
                result.append({"role": "user", "content": message["content"]})
        return result

    @staticmethod
    def convert_tools(tools):
        return [{"type": "function", "function": tool} for tool in tools]

    def complete(self, system, messages, tools, allow_tools=True):
        import openai

        kwargs = {
            "model": self.model,
            "messages": self.convert_messages(system, messages, mistral=self.config.provider == "mistral"),
        }
        if self.config.provider == "ollama" and self.config.thinking_off:
            kwargs["reasoning_effort"] = "none"
        if tools:
            kwargs["tools"] = self.convert_tools(tools)
            if not allow_tools:
                kwargs["tool_choice"] = "none"
        try:
            response = self.client.chat.completions.create(**kwargs)
        except openai.APIError as error:
            raise ProviderError(_error_text(error, self.config.api_key)) from error
        choices = getattr(response, "choices", None) or []
        if not choices or not getattr(choices[0], "message", None):
            raise ProviderError(_("The AI provider returned an invalid or empty response."))
        message = choices[0].message
        calls = [
            {"id": call.id, "name": call.function.name, "arguments": _parse_arguments(call.function.arguments)}
            for call in (message.tool_calls or [])
            if getattr(call, "function", None)
        ]
        return Reply(text=message_text(message.content), tool_calls=calls)


class AnthropicProvider:
    """
    Claude über die Messages API. Aktuelle Modelle (z. B. claude-sonnet-5-5)
    denken immer mit; ihre Denkschritte (``thinking``-Blöcke) werden
    gespeichert und unverändert zurückgegeben, sonst fehlt dem Modell der
    Gedankengang zwischen den Werkzeugaufrufen. Direkt bei Anthropic (ohne
    AI_BASE_URL) springt bei einer Ablehnung serverseitig ein anderes Modell
    ein (``fallbacks: "default"``).
    """
    NAME = "anthropic"
    FALLBACK_BETA = "server-side-fallback-2026-07-01"

    def __init__(self, config=None):
        from anthropic import Anthropic

        self.config = config = config or current()
        self.client = Anthropic(
            api_key=config.api_key,
            base_url=config.base_url or None,
            timeout=config.timeout,
            max_retries=config.max_retries,
        )
        self.model = config.model
        self.use_fallback = not config.base_url

    @classmethod
    def convert_messages(cls, messages):
        """
        Claude erwartet Werkzeug-Ergebnisse als Benutzer-Nachricht; mehrere
        Ergebnisse hintereinander kommen in dieselbe Nachricht. Eigene
        Antworten gehen im Originalformat zurück (mit Denkschritten).
        """
        result = []
        for message in messages:
            if message["role"] == "assistant" and message.get("provider") == cls.NAME and message.get("raw"):
                result.append({"role": "assistant", "content": message["raw"]})
            elif message["role"] == "assistant":
                blocks = []
                if message.get("content"):
                    blocks.append({"type": "text", "text": message["content"]})
                for call in message.get("tool_calls") or []:
                    blocks.append({"type": "tool_use", "id": call["id"], "name": call["name"],
                                   "input": call["arguments"]})
                result.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
            elif message["role"] == "tool":
                block = {"type": "tool_result", "tool_use_id": message["tool_call_id"],
                         "content": cls.tool_content(message)}
                previous = result[-1] if result else None
                if previous and previous["role"] == "user" and isinstance(previous["content"], list) \
                        and previous["content"] and previous["content"][0].get("type") == "tool_result":
                    previous["content"].append(block)
                else:
                    result.append({"role": "user", "content": [block]})
            else:
                result.append({"role": "user", "content": message["content"]})
        return result

    @staticmethod
    def tool_content(message):
        """
        Inhalt eines Werkzeug-Ergebnisses; eine lokal nicht lesbare Datei
        (PDF oder Bild) wird als Dokument bzw. Bild mitgegeben.
        """
        file = message.get("file")
        if not file:
            return message["content"]
        import base64

        with open(file["path"], "rb") as handle:
            data = base64.standard_b64encode(handle.read()).decode("ascii")
        kind = "document" if file["media_type"] == "application/pdf" else "image"
        return [
            {"type": "text", "text": message["content"]},
            {"type": kind, "source": {"type": "base64", "media_type": file["media_type"], "data": data}},
        ]

    @staticmethod
    def convert_tools(tools):
        return [
            {"name": tool["name"], "description": tool["description"], "input_schema": tool["parameters"]}
            for tool in tools
        ]

    def complete(self, system, messages, tools, allow_tools=True):
        import anthropic

        kwargs = {
            "model": self.model,
            "max_tokens": settings.AI_MAX_TOKENS,
            "system": system,
            "messages": self.convert_messages(messages),
        }
        if settings.AI_EFFORT:
            kwargs["output_config"] = {"effort": settings.AI_EFFORT}
        if tools:
            kwargs["tools"] = self.convert_tools(tools)
            if not allow_tools:
                kwargs["tool_choice"] = {"type": "none"}
        try:
            if self.use_fallback:
                response = self.client.beta.messages.create(
                    **kwargs, betas=[self.FALLBACK_BETA], fallbacks="default",
                )
            else:
                response = self.client.messages.create(**kwargs)
        except anthropic.APIError as error:
            raise ProviderError(_error_text(error, self.config.api_key)) from error
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            raise RefusalError(getattr(details, "category", None))
        texts, calls, raw = [], [], []
        for block in response.content:
            if block.type == "fallback":
                # Nur Hinweis auf den Modellwechsel, nicht zurückgeben
                continue
            raw.append(block.model_dump(mode="json", exclude_none=True))
            if block.type == "text":
                texts.append(block.text)
            elif block.type == "tool_use":
                calls.append({"id": block.id, "name": block.name, "arguments": _parse_arguments(block.input)})
        if response.stop_reason == "max_tokens":
            # Abgeschnitten: unvollständige Werkzeugaufrufe nicht ausführen
            raise ProviderError("The answer was cut off (AI_MAX_TOKENS reached).")
        return Reply(
            text="\n\n".join(text for text in texts if text), tool_calls=calls, provider=self.NAME, raw=raw,
        )


class ChatGPTResponsesProvider:
    """Responses-API-Adapter für das ChatGPT-Kontingent (SIWC-Preview)."""
    NAME = "chatgpt"
    TOOL_NAMESPACE = "priscoma"

    def __init__(self, config=None):
        self.config = config or current()
        self.model = self.config.model

    @classmethod
    def convert_messages(cls, messages):
        """Anbieterneutrale Historie in Responses-Input-Items umwandeln."""
        result = []
        for message in messages:
            if message["role"] == "assistant":
                if message.get("provider") == cls.NAME and message.get("raw"):
                    result.extend(item for item in message["raw"] if item.get("type") != "web_search_call")
                    continue
                if message.get("content"):
                    result.append({"type": "message", "role": "assistant", "content": [
                        {"type": "output_text", "text": message["content"]},
                    ]})
                for call in message.get("tool_calls") or []:
                    result.append({
                        "type": "function_call", "call_id": call["id"], "name": call["name"],
                        "namespace": cls.TOOL_NAMESPACE, "arguments": json.dumps(call["arguments"], ensure_ascii=False),
                    })
            elif message["role"] == "tool":
                result.append({"type": "function_call_output", "call_id": message["tool_call_id"],
                               "output": message["content"]})
                file = message.get("file") or {}
                if file.get("media_type", "").startswith("image/"):
                    # SIWC/Responses nimmt Bilder als input_image entgegen. Sie
                    # stehen als eigene User-Message nach dem Tool-Ergebnis.
                    import base64

                    with open(file["path"], "rb") as handle:
                        encoded = base64.b64encode(handle.read()).decode("ascii")
                    result.append({"type": "message", "role": "user", "content": [
                        {"type": "input_text", "text": "The image file attached to the preceding tool result is included below."},
                        {"type": "input_image", "image_url": f"data:{file['media_type']};base64,{encoded}",
                         "detail": "high"},
                    ]})
                elif file.get("media_type") == "application/pdf":
                    # Die SIWC-Preview unterstützt hier kein direktes PDF-Item.
                    # Dokumente gehen über extrahierten Text bzw. Dokument-KI.
                    result.append({"type": "message", "role": "user", "content": [
                        {"type": "input_text", "text": "The PDF could not be sent directly through this ChatGPT preview. Use the extracted text or document AI result."},
                    ]})
            else:
                result.append({"type": "message", "role": "user", "content": [
                    {"type": "input_text", "text": message["content"]},
                ]})
        return result

    @classmethod
    def convert_tools(cls, tools):
        if not tools:
            return []
        return [{
            "type": "namespace", "name": cls.TOOL_NAMESPACE,
            "description": "Priscoma contract assistant tools",
            "tools": [{
                "type": "function", "name": item["name"], "description": item["description"],
                "parameters": item["parameters"], "strict": False,
            } for item in tools],
        }]

    def complete(self, system, messages, tools, allow_tools=True):
        import openai

        from . import chatgpt_auth

        payload = {
            "model": self.model,
            "store": False,
            "stream": True,
            "instructions": system,
            "input": self.convert_messages(messages),
            "include": ["reasoning.encrypted_content"],
        }
        chosen_tools = self.convert_tools(tools) if allow_tools else []
        if chosen_tools:
            payload.update(tools=chosen_tools, tool_choice="auto", parallel_tool_calls=True)
        if settings.AI_EFFORT in {"low", "medium", "high"}:
            payload["reasoning"] = {"effort": settings.AI_EFFORT}

        from .chatgpt_auth import ChatGPTAuthError

        for attempt in range(2):
            try:
                token = chatgpt_auth.get_access_token()
                client = openai.OpenAI(api_key=token, base_url="https://api.openai.com/v1", timeout=self.config.timeout,
                                       max_retries=0)
                stream = client.responses.create(**payload)
                text, items, completed = [], [], False
                for event in stream:
                    kind = getattr(event, "type", "")
                    if kind == "response.output_text.delta":
                        delta = getattr(event, "delta", "")
                        if delta:
                            text.append(delta)
                    elif kind == "response.output_item.done":
                        item = getattr(event, "item", {})
                        if hasattr(item, "model_dump"):
                            item = item.model_dump(mode="json", exclude_none=True)
                        elif not isinstance(item, dict):
                            item = vars(item)
                        if item.get("type") == "web_search_call":
                            continue
                        if self._is_refusal(item):
                            raise RefusalError("provider_refusal")
                        items.append(item)
                    elif kind in {"response.failed", "response.incomplete", "error"}:
                        raise ProviderError("ChatGPT could not complete this response.")
                    elif kind == "response.completed":
                        completed = True
                    if kind == "response.completed" and not items:
                        response = getattr(event, "response", None)
                        output = getattr(response, "output", []) if response else []
                        for item in output:
                            if hasattr(item, "model_dump"):
                                item = item.model_dump(mode="json", exclude_none=True)
                            if isinstance(item, dict) and item.get("type") != "web_search_call":
                                items.append(item)
                if not completed:
                    raise ProviderError("ChatGPT ended the response stream before it completed.")
                calls = []
                for item in items:
                    if item.get("type") != "function_call":
                        continue
                    call_id = item.get("call_id")
                    name = item.get("name")
                    if not call_id or not name:
                        raise ProviderError("ChatGPT returned an invalid tool call.")
                    calls.append({"id": call_id, "name": name, "arguments": _parse_arguments(item.get("arguments"))})
                return Reply(text="".join(text), tool_calls=calls, provider=self.NAME, raw=items)
            except ChatGPTAuthError as error:
                raise ProviderError(str(error)) from error
            except openai.APIStatusError as error:
                if error.status_code == 401 and attempt == 0:
                    try:
                        chatgpt_auth.get_access_token(token)
                    except ChatGPTAuthError as auth_error:
                        raise ProviderError(str(auth_error)) from auth_error
                    continue
                raise ProviderError(_error_text(error, token)) from error
            except openai.APIError as error:
                raise ProviderError(_error_text(error, token)) from error
        raise ProviderError("ChatGPT could not complete this response.")

    @staticmethod
    def _is_refusal(item):
        return item.get("type") == "message" and any(
            part.get("type") == "refusal" for part in item.get("content", []) if isinstance(part, dict)
        )


PROVIDERS = {
    "openai": OpenAIProvider,
    # Ollama spricht die OpenAI-Schnittstelle (Version 0.5.0); ein
    # API-Schlüssel ist nicht nötig
    "ollama": OpenAIProvider,
    # Mistral (Version 0.8.0): ebenfalls die OpenAI-Schnittstelle
    "mistral": OpenAIProvider,
    "anthropic": AnthropicProvider,
    "chatgpt": ChatGPTResponsesProvider,
}


def get_provider(config=None):
    """
    Anbieter laut Konfiguration (ohne Angabe die gültige, siehe
    assistant.config). Fehlt das Modell, gibt es einen ProviderError.
    """
    config = config or current()
    provider_class = PROVIDERS.get(config.provider)
    if provider_class is None:
        raise ProviderError(f"Unknown AI provider “{config.provider}”.")
    if not config.model:
        raise ProviderError("No AI model is set.")
    return provider_class(config)


def _error_text(error, api_key=""):
    """
    Kurze Fehlermeldung ohne Zugangsdaten (Status und Text des Anbieters).
    """
    status = getattr(error, "status_code", None)
    name = type(error).__name__
    if name in {"APITimeoutError", "TimeoutError"}:
        return _("The AI provider request timed out. Increase this profile's timeout or check the provider.")
    if name in {"APIConnectionError", "ConnectError"}:
        return _("Could not connect to the AI provider. Check the API address and network connection.")
    if name in {"AuthenticationError", "PermissionDeniedError"} or status in {401, 403}:
        return _("The AI provider rejected the credentials or access. Check the API key and account permissions.")
    if name == "NotFoundError" or status == 404:
        return _("The requested model or provider endpoint was not found. Check the model ID and API address.")
    if name in {"BadRequestError", "UnprocessableEntityError"} or status in {400, 422}:
        return _("The AI provider rejected the request (HTTP %(status)s). Check model capabilities and request settings.") % {
            "status": status or "?",
        }
    message = getattr(error, "message", None) or str(error)
    message = message.replace(api_key, "***") if api_key else message
    return f"{status}: {message}" if status else message
