"""Sichere Upload-, Duplikat- und Zuordnungslogik für die Inbox."""

import hashlib
from pathlib import Path

from django.core.exceptions import PermissionDenied
from django.core.files import File
from django.db import transaction
from django.utils.text import get_valid_filename

from . import documents, permissions as perms
from .models import Document, InboxDocument


class InboxBusy(Exception):
    """Das Dokument wird gerade verarbeitet oder ist bereits zugeordnet."""


def file_sha256(upload):
    """Berechnet eine Prüfsumme, ohne die Uploadposition zu verändern."""
    try:
        upload.seek(0)
    except (AttributeError, OSError):
        pass
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    try:
        upload.seek(0)
    except (AttributeError, OSError):
        pass
    return digest.hexdigest()


def duplicate_for(owner, digest):
    """Vorhandener gleicher Upload dieses Benutzers, unabhängig vom Status."""
    return InboxDocument.objects.filter(owner=owner, sha256=digest).select_related("document").first()


def assign_to_contract(item, user, contract):
    """Verschiebt ein Inbox-Dokument nach Bestätigung in einen Vertrag."""
    new_file_name = ""
    try:
        with transaction.atomic():
            item = InboxDocument.objects.select_for_update().get(pk=item.pk, owner=user)
            if item.status in (InboxDocument.Status.ANALYZING, InboxDocument.Status.ASSIGNED) or not item.file:
                raise InboxBusy
            if not perms.can_change(user, contract):
                raise PermissionDenied

            old_file = item.file
            stem = Path(item.original_name).stem
            display_name = get_valid_filename(stem)[:200] or "Document"
            document = Document(
                contract=contract, name=display_name, source=Document.Source.UPLOAD, created_by=user,
            )
            with old_file.open("rb") as source:
                document.file.save(item.original_name, File(source), save=False)
            new_file_name = document.file.name
            document.full_clean()
            document.save()

            # Das Inbox-Objekt behält Prüfsumme und Verlauf, aber verweist nach
            # dem Commit nur noch auf das Vertragsdokument. Die alte Datei wird
            # erst gelöscht, wenn die Datenbanktransaktion erfolgreich war.
            item.file = ""
            item.document = document
            item.status = InboxDocument.Status.ASSIGNED
            item.analysis_error = ""
            item.save(update_fields=["file", "document", "status", "analysis_error", "updated_at"])
            documents.delete_file_on_commit(old_file)
            return document
    except Exception:
        if new_file_name:
            default_storage = Document._meta.get_field("file").storage
            default_storage.delete(new_file_name)
        raise
