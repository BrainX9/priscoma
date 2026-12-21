"""Verschlüsselung kurzlebiger KI-Testkonfigurationen in der Datenbank."""

import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings

CONFIG_TTL_SECONDS = 45 * 60


class AITestConfigError(ValueError):
    """Die gespeicherte Testkonfiguration kann nicht mehr entschlüsselt werden."""


def _fernet():
    material = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=b"priscoma-ai-test-config-v1",
        info=b"short-lived-ai-test-config-encryption",
    ).derive(settings.SECRET_KEY.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(material))


def encrypt_config(config):
    """Verschlüsselt serialisierte Konfigurationsdaten mit dem Instanzschlüssel."""
    return "v1:" + _fernet().encrypt(config.encode("utf-8")).decode("ascii")


def decrypt_config(ciphertext):
    """Entschlüsselt ausschließlich das bekannte Format; Fehler enthalten keine Nutzdaten."""
    if not ciphertext or not ciphertext.startswith("v1:"):
        raise AITestConfigError("Unknown AI test configuration format.")
    try:
        return _fernet().decrypt(ciphertext[3:].encode("ascii"), ttl=CONFIG_TTL_SECONDS).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, ValueError):
        raise AITestConfigError("AI test configuration could not be decrypted.") from None
