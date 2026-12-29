"""
Hinweis auf Neuerungen nach einem Update (Version 0.10.0).

Jeder Benutzer sieht nach einem Update einmal ein Fenster mit den Einträgen
der Versionen, die neuer sind als ``UserPreferences.seen_version`` (höchstens
``MAX_PENDING``, neueste zuerst). Schließen oder „Verstanden“ setzt
``seen_version`` auf ``APP_VERSION``. Neue Benutzer bekommen die aktuelle
Version gleich beim Anlegen; für sie ist nichts neu.

Die Texte stehen hier statt bei GitHub, damit sie ohne Internet und
übersetzt erscheinen. Eine Version ohne Eintrag (z. B. nur Fehler behoben)
zeigt kein Fenster. Punkte mit ``superuser_only`` sehen nur Superuser.
"""

from dataclasses import dataclass, field

from django.conf import settings
from django.utils.translation import gettext_lazy as _

from .update_check import parse_version, release_url

# Höchstzahl der Versionen im Fenster nach dem Anmelden
MAX_PENDING = 3


@dataclass(frozen=True)
class Item:
    text: str
    superuser_only: bool = False


@dataclass(frozen=True)
class Entry:
    version: str
    title: str
    items: tuple = field(default_factory=tuple)

    @property
    def release_url(self):
        return release_url(self.version)

    def visible_items(self, user):
        return [item for item in self.items if not item.superuser_only or user.is_superuser]


ENTRIES = (
    Entry("0.9.0", _("Paperless inside Priscoma"), (
        Item(_("If Paperless is connected via its API, Paperless documents open directly in Priscoma. "
               "Everyone who may read a contract can open its documents, even without an account "
               "in Paperless.")),
        Item(_("Uploaded documents can be transferred to Paperless with one button.")),
        Item(_("New page Administration › Paperless. Email, single sign-on and the AI assistant are now "
               "set up only in Administration."), superuser_only=True),
    )),
    Entry("0.9.2", _("The assistant spots duplicates"), (
        Item(_("The AI assistant points out contract partners, categories and consumers that are probably "
               "the same – for example several entries for one insurance company – and explains how to merge "
               "them.")),
        Item(_("Before it proposes a new contract partner, it looks for similar existing entries and "
               "proposes those instead. This applies to new conversations.")),
    )),
    Entry("0.10.0", _("What's new after an update"), (
        Item(_("After each update, this window shows once what has changed. You can read it again at any "
               "time under “What's new” in the user menu.")),
    )),
    Entry("0.11.0", _("System emails"), (
        Item(_("Members of the new group “Systemmail” receive this summary of what's new by email after each "
               "update. Administrators decide who is in the group.")),
        Item(_("Superusers in the group also receive an email when a new version is available. Superusers and "
               "administrators were added to the group with this update."), superuser_only=True),
    )),
    Entry("0.12.0", _("Several values per filter"), (
        Item(_("In the contract list, the filters for main category, category, consumer, payment method and "
               "contract partner now take several values – for example “Me” and “Household” together. "
               "Contracts matching any of the ticked values are shown.")),
    )),
    Entry("0.13.0", _("Notice periods and sharing several entries"), (
        Item(_("Contracts have a notice period and an automatic renewal. The contract page shows until when "
               "the current term runs and the last day to cancel – also after renewals.")),
        Item(_("Reminders can use this date: for example the first email a month before, then every week, "
               "three emails in total. After a renewal the reminder applies to the next period.")),
        Item(_("In the lists you can tick several entries and share them in one step, or hand them over to "
               "another owner.")),
    )),
    Entry("0.14.0", _("Contracts Manager is now called Priscoma"), (
        Item(_("New name, same app: Priscoma stands for Private Insurance, Subscription & Contract "
               "Management. Your data and settings stay as they are.")),
        Item(_("Docker image: brainx9/priscoma. The old name brainx9/contracts-manager still receives updates "
               "for a while. Change the image in your Compose file; the release notes describe the steps."),
             superuser_only=True),
    )),
    Entry("0.14.1", _("Priscoma now also names subscriptions"), (
        Item(_("The full name is now Private Insurance, Subscription & Contract Management.")),
    )),
    Entry("0.15.0", _("More AI choices and formatted assistant replies"), (
        Item(_("Save additional AI provider configurations and choose one for each assistant conversation. The "
               "previous connection remains the default."), superuser_only=True),
        Item(_("Assistant replies and notes support Markdown formatting.")),
    )),
    Entry("0.16.0", _("Shared ChatGPT sign-in and clearer AI profiles"), (
        Item(_("Administrators can connect one shared ChatGPT account. Requests made with it count toward that account's usage limits."), superuser_only=True),
        Item(_("AI profiles now have separate defaults for language models and document AI. Administrators can add, edit and choose those defaults in one list."), superuser_only=True),
    )),
    Entry("0.16.1", _("More reliable ChatGPT sign-in"), (
        Item(_("ChatGPT sign-in now uses the required persistent host identifier format."), superuser_only=True),
    )),
    Entry("0.16.2", _("OIDC endpoint URLs keep their paths"), (
        Item(_("Single sign-on settings now preserve provider endpoint paths, including trailing slashes."),
             superuser_only=True),
    )),
    Entry("0.17.0", _("More control over AI requests"), (
        Item(_("Set a request timeout and, for Ollama, turn off model thinking per AI configuration."), superuser_only=True),
        Item(_("Load available provider models into a searchable list, or enter a model manually."), superuser_only=True),
        Item(_("Choose the AI configuration for your next assistant message without losing the conversation.")),
        Item(_("Administrators using the legacy Contracts Manager image see migration guidance."), superuser_only=True),
    )),
    Entry("0.17.1", _("Long-running AI configuration tests"), (
        Item(_("AI configuration tests now run in the background and use the selected profiles' request timeouts."),
             superuser_only=True),
        Item(_("The test page shows progress while a local model reads scans and photos."), superuser_only=True),
    )),
    Entry("0.18.0", _("Multi-document chat and personal contract reports"), (
        Item(_("Attach up to five documents to one assistant message. Each document is processed and shown in the conversation history.")),
        Item(_("Create a weekly report of upcoming cancellation deadlines and missing contract information. The structured facts remain available when AI summaries are unavailable.")),
        Item(_("Choose a personal report profile and subscribe to weekly email delivery. Report details are checked against your current contract access.")),
    )),
    Entry("0.18.1", _("AI-assisted contract terms"), (
        Item(_("When proposing a new contract, the AI assistant checks the start date, term, notice period and automatic renewal in the document and asks about missing details.")),
    )),
    Entry("0.18.2", _("Weekly report worker fix"), (
        Item(_("Weekly reports now run correctly when no AI profile is selected.")),
    )),
    Entry("0.18.3", _("AI model list loading fix"), (
        Item(_("Loading available models now submits the request to the AI settings page correctly.")),
    )),
    Entry("0.19.0", _("Document inbox and report prompt settings"), (
        Item(_("Upload documents to a personal inbox, then review AI suggestions before changing contracts.")),
        Item(_("Inbox API keys are personal, shown once, stored as hashes and can be revoked at any time.")),
        Item(_("Office documents are rejected by inbox uploads; supported PDFs, images and text files can be assigned manually.")),
        Item(_("Personal report prompts can be edited and reset to the built-in default.")),
    )),
)


def version_key(version):
    """Version als Zahlen zum Vergleichen; leer oder unbekannt = älter als alles."""
    return parse_version(version) or (0, 0, 0)


def entries_for(user, seen="", limit=None):
    """
    Einträge bis zur installierten Version, die neuer als ``seen`` sind,
    neueste zuerst; nur mit Punkten, die der Benutzer sehen darf.
    """
    current = version_key(settings.APP_VERSION)
    after = version_key(seen)
    result = []
    for entry in sorted(ENTRIES, key=lambda entry: version_key(entry.version), reverse=True):
        key = version_key(entry.version)
        if key > current or key <= after:
            continue
        items = entry.visible_items(user)
        if items:
            result.append((entry, items))
    return result[:limit] if limit else result


def pending(user, seen):
    """Einträge für das Fenster nach dem Anmelden (leer, wenn nichts neu ist)."""
    if not (user and user.is_authenticated) or seen == settings.APP_VERSION:
        return []
    return entries_for(user, seen, limit=MAX_PENDING)


def mark_seen(user):
    from .models import UserPreferences

    UserPreferences.objects.update_or_create(user=user, defaults={"seen_version": settings.APP_VERSION})


def set_for_new_user(sender, instance, created, raw=False, **kwargs):
    """Neue Benutzer: aktuelle Version als gesehen (nicht beim Import eines Backups)."""
    if not created or raw:
        return
    from .models import UserPreferences

    UserPreferences.objects.get_or_create(user=instance, defaults={"seen_version": settings.APP_VERSION})
