"""Erzeugung und Prüfung benutzergebundener Inbox-API-Schlüssel."""

import hashlib
import hmac
import secrets

from django.utils import timezone

from .models import InboxApiKey

TOKEN_PREFIX = "priscoma_inbox_"


def create_key(user, name):
    """Speichert nur den Hash und gibt den Klartext genau einmal zurück."""
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    key = InboxApiKey.objects.create(
        user=user,
        name=name,
        token_prefix=token[:32],
        token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
    )
    return key, token


def authenticate_token(token):
    """Liefert den aktiven Benutzer eines gültigen Bearer-Schlüssels."""
    if not isinstance(token, str) or not token.startswith(TOKEN_PREFIX) or len(token) > 160:
        return None
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    key = InboxApiKey.objects.select_related("user").filter(
        token_prefix=token[:32], token_hash=digest, revoked_at__isnull=True,
    ).first()
    if key is None or not key.user.is_active or not hmac.compare_digest(key.token_hash, digest):
        return None
    InboxApiKey.objects.filter(pk=key.pk).update(last_used_at=timezone.now())
    return key.user
