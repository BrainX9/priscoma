import posixpath
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.db import connection, models, transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator, MaxValueValidator, MinValueValidator
from django.utils.translation import gettext_lazy as _
from guardian.models import GroupObjectPermissionBase, UserObjectPermissionBase

from . import documents, logos, paperless

# Kennung für die PostgreSQL-Sperre bei der Vergabe von Contract.reference
REFERENCE_LOCK_ID = 2001

# Rundung auf Cent für Summen
CENT = Decimal('0.01')


class Country(models.TextChoices):
    """
    Länderauswahl für Vertragspartner (ISO-3166-Code, übersetzbarer Name)
    """
    DE = 'DE', _('Germany')
    AT = 'AT', _('Austria')
    CH = 'CH', _('Switzerland')
    NL = 'NL', _('Netherlands')
    BE = 'BE', _('Belgium')
    LU = 'LU', _('Luxembourg')
    FR = 'FR', _('France')
    IT = 'IT', _('Italy')
    ES = 'ES', _('Spain')
    PL = 'PL', _('Poland')
    CZ = 'CZ', _('Czechia')
    DK = 'DK', _('Denmark')
    GB = 'GB', _('United Kingdom')
    IE = 'IE', _('Ireland')
    SE = 'SE', _('Sweden')
    US = 'US', _('United States')
    OTHER = 'XX', _('Other')


class OwnedModel(models.Model):
    """
    Basis für Objekte mit Berechtigungen (Version 0.3a beta).

    - Eigentümer: Feld "owner", genau einer pro Objekt, hat alle Rechte
      (siehe contracts.backends.OwnerBackend). PROTECT verhindert, dass ein
      Benutzer gelöscht wird, solange ihm Objekte gehören.
    - Leser und Bearbeiter: Rechte pro Objekt über django-guardian
      (siehe contracts.permissions).
    """
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owned_%(class)s_set",
        verbose_name=_("owner"),
    )

    class Meta:
        abstract = True


class Provider(OwnedModel):
    """
    Stammdaten: Vertragspartner
    """
    name = models.CharField(_("name"), max_length=200)
    street = models.CharField(_("street"), max_length=255, blank=True)
    postal_code = models.CharField(_("postal code"), max_length=20, blank=True)
    city = models.CharField(_("city"), max_length=100, blank=True)
    country = models.CharField(_("country"), max_length=2, choices=Country.choices, default=Country.DE)
    email = models.EmailField(_("email"), blank=True)
    customer_number = models.CharField(_("customer number"), max_length=100, blank=True)
    contact_person = models.CharField(_("contact person"), max_length=200, blank=True)
    notes = models.TextField(_("notes"), blank=True)
    # Version 0.2 beta: Verknüpfung mit Paperless-ngx
    paperless_correspondent_id = models.PositiveIntegerField(
        _("correspondent ID (Paperless)"),
        null=True, blank=True,
        validators=[MinValueValidator(1)],
        help_text=_("ID of the correspondent in Paperless-ngx"),
    )
    # Version 0.4 beta: Logo (siehe contracts.logos)
    logo = models.ImageField(
        _("logo"),
        upload_to=logos.logo_upload_to,
        blank=True,
        validators=[logos.validate_logo],
        help_text=_("PNG, JPEG or WebP, at most 2 MB. It is reduced to 256 pixels."),
    )

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # Neu hochgeladene Logos verkleinern und ohne Metadaten speichern
        if self.logo and not self.logo._committed:
            self.logo.save("logo.png", logos.process_image(self.logo), save=False)
        super().save(*args, **kwargs)

    @property
    def paperless_correspondent_url(self):
        """
        Link zu den Dokumenten dieses Korrespondenten in Paperless (oder None).
        """
        return paperless.correspondent_url(self.paperless_correspondent_id)

    class Meta:
        verbose_name = _("contract partner")
        verbose_name_plural = _("contract partners")
        constraints = [
            # Eindeutig pro Eigentümer, damit andere Benutzer nicht über
            # Fehlermeldungen von fremden Partnern erfahren
            models.UniqueConstraint(fields=["owner", "name"], name="unique_provider_owner_name"),
        ]


class Category(OwnedModel):
    """
    Stammdaten: Kategorie
    """
    name = models.CharField(_("name"), max_length=200)
    parent = models.ForeignKey(
        'self', on_delete=models.PROTECT, null=True, blank=True, related_name='children',
        verbose_name=_("main category"),
    )

    def __str__(self):
        if self.parent:
            return f"{self.parent.name} / {self.name}"
        return self.name

    def clean(self):
        # Prüfe, ob die Kategorie zwei Ebenen hat (überprüfung auf mehr als zwei Ebenen)
        if self.parent and self.parent.parent:
            raise ValidationError(_("Only two levels are allowed: main categories and subcategories."))
        # Eine Kategorie mit Unterkategorien kann nicht selbst Unterkategorie
        # werden, sonst entstünden drei Ebenen (Version 0.3d)
        if self.parent_id is not None and self.pk is not None:
            if self.parent_id == self.pk:
                raise ValidationError(_("A category cannot be its own main category."))
            if self.children.exists():
                raise ValidationError(
                    _("A category with subcategories cannot become a subcategory itself.")
                )

    def save(self, *args, **kwargs):
        self.full_clean()  # Validierung aufrufen
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = _("category")
        verbose_name_plural = _("categories")
        constraints = [
            # Eindeutig pro Eigentümer und Hauptkategorie
            models.UniqueConstraint(
                fields=["owner", "parent", "name"], nulls_distinct=False,
                name="unique_category_owner_parent_name",
            )
        ]


def category_tree_order(queryset):
    """
    Sortiert Kategorien wie einen Baum: jede Hauptkategorie, direkt danach
    ihre Unterkategorien (alphabetisch).
    """
    from django.db.models import F
    from django.db.models.functions import Coalesce, Lower

    return queryset.select_related("parent").order_by(
        Lower(Coalesce("parent__name", "name")),
        F("parent").asc(nulls_first=True),
        Lower("name"),
    )


class Consumer(OwnedModel):
    """
    Stammdaten: Verbraucher (Person, Fahrzeug, Haushalt)
    """
    name = models.CharField(_("name"), max_length=200)
    # Version 0.2 beta. Text statt Zahl, damit auch Kennzeichen oder
    # Nummern mit führender Null passen.
    number = models.CharField(_("number"), max_length=100, blank=True)
    notes = models.TextField(_("notes"), blank=True)

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = _("consumer")
        verbose_name_plural = _("consumers")
        constraints = [
            models.UniqueConstraint(fields=["owner", "name"], name="unique_consumer_owner_name"),
        ]


class PaymentMethod(OwnedModel):
    """
    Stammdaten: Zahlungsmethode (Version 0.2.0), z. B. PayPal oder
    Lastschrift. Nicht zu verwechseln mit der Zahlweise
    (CostEntry.payment_interval).
    """
    name = models.CharField(_("name"), max_length=200)
    # Gleiche Regeln wie Provider.logo (siehe contracts.logos)
    icon = models.ImageField(
        _("icon"),
        upload_to=logos.payment_icon_upload_to,
        blank=True,
        validators=[logos.validate_image],
        help_text=_("PNG, JPEG or WebP, at most 2 MB. It is reduced to 256 pixels."),
    )

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # Neu hochgeladene Icons verkleinern und ohne Metadaten speichern
        if self.icon and not self.icon._committed:
            self.icon.save("icon.png", logos.process_image(self.icon), save=False)
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = _("payment method")
        verbose_name_plural = _("payment methods")
        constraints = [
            models.UniqueConstraint(fields=["owner", "name"], name="unique_paymentmethod_owner_name"),
        ]


class Contract(OwnedModel):
    """
    Vertrag
    """

    class Status(models.TextChoices):
        # Version 0.7.0: Ampel in der Vertragsliste (grün, orange, rot, grau)
        ACTIVE = "active", _("Active")
        NOTICE_SENT = "notice_sent", _("Notice sent")
        CANCELLED = "cancelled", _("Cancelled")
        ARCHIVED = "archived", _("Archived")

    name = models.CharField(_("name"), max_length=200)
    # PROTECT: Stammdaten mit Verträgen können nicht gelöscht werden
    provider = models.ForeignKey(Provider, on_delete=models.PROTECT, verbose_name=_("contract partner"))
    # Optional seit 0.9 beta (z. B. alte Verträge ohne bekanntes Datum)
    start_date = models.DateField(_("start date"), null=True, blank=True)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, verbose_name=_("category"))
    # Optional seit 0.9 beta
    consumer = models.ForeignKey(
        Consumer, on_delete=models.PROTECT, null=True, blank=True, verbose_name=_("consumer"),
    )
    # Version 0.2.0, optional
    payment_method = models.ForeignKey(
        PaymentMethod, on_delete=models.PROTECT, null=True, blank=True, verbose_name=_("payment method"),
    )

    # Neue Felder für Phase 1b
    reference = models.CharField(
        _("reference"), max_length=200, unique=True, editable=False, null=True, blank=True,
    )
    contract_number = models.CharField(_("contract number"), max_length=200, blank=True)
    short_description = models.CharField(_("short description"), max_length=255, blank=True)
    notes = models.TextField(_("notes"), blank=True)
    term_value = models.PositiveIntegerField(_("term"), null=True, blank=True)
    term_unit = models.CharField(
        _("term unit"),
        max_length=20,
        choices=[
            ('days', _('days')),
            ('weeks', _('weeks')),
            ('months', _('months')),
            ('quarters', _('quarters')),
            ('years', _('years')),
        ],
        null=True, blank=True
    )
    # Version 0.13.0 (#22): Kündigungsfrist und automatische Verlängerung;
    # Laufzeitende und "kündigen bis" berechnet contracts.terms
    notice_value = models.PositiveIntegerField(_("notice period"), null=True, blank=True)
    notice_unit = models.CharField(
        _("notice period unit"), max_length=20, null=True, blank=True,
        choices=[("days", _("days")), ("weeks", _("weeks")), ("months", _("months"))],
    )
    renewal_value = models.PositiveIntegerField(
        _("automatic renewal"), null=True, blank=True,
        help_text=_("Period by which the contract renews itself after the term, if not cancelled."),
    )
    renewal_unit = models.CharField(
        _("renewal unit"), max_length=20, null=True, blank=True,
        choices=[("days", _("days")), ("weeks", _("weeks")), ("months", _("months")),
                 ("quarters", _("quarters")), ("years", _("years"))],
    )

    # Version 0.7.0: Status und Datum, zu dem gekündigt ist. Archivierte
    # Verträge ruhen: keine Summen, keine Erinnerungen (siehe ACTIVE_STATUSES).
    status = models.CharField(_("status"), max_length=20, choices=Status.choices, default=Status.ACTIVE)
    cancelled_as_of = models.DateField(_("cancelled as of"), null=True, blank=True)
    # Version 0.8.0: Vorgängervertrag. Der Nachfolger ist die Gegenrichtung
    # (contract.successor_contract), damit beide Seiten nie auseinanderlaufen.
    predecessor = models.OneToOneField(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="successor",
        verbose_name=_("predecessor contract"),
    )

    def __str__(self):
        return self.name

    @property
    def is_archived(self):
        return self.status == self.Status.ARCHIVED

    @property
    def successor_contract(self):
        """Nachfolgevertrag oder None (Gegenrichtung von predecessor)."""
        try:
            return self.successor
        except Contract.DoesNotExist:
            return None

    @property
    def current_cost_entry(self):
        """
        Gibt den aktuell gültigen Kosteneintrag zurück (oder None).
        Das ist der Eintrag mit dem jüngsten 'valid_from', das nicht in der
        Zukunft liegt. Bei gleichem Datum gilt der zuletzt angelegte Eintrag.

        Wurden die Kosten mit prefetch_related("costs") geladen, entsteht
        keine weitere Abfrage (wichtig für Listen mit vielen Verträgen).
        """
        today = timezone.localdate()
        if "costs" in getattr(self, "_prefetched_objects_cache", {}):
            valid = [entry for entry in self.costs.all() if entry.valid_from <= today]
            return max(valid, key=lambda entry: (entry.valid_from, entry.id), default=None)
        return (
            self.costs.filter(valid_from__lte=today)
            .order_by('-valid_from', '-id')
            .first()
        )

    @property
    def current_cost(self):
        """
        Gibt den aktuellen Betrag des Vertrags zurück (in seiner Zahlweise).
        """
        entry = self.current_cost_entry
        return entry.amount if entry else None

    @property
    def current_monthly_cost(self):
        """
        Gibt den aktuellen Betrag auf einen Monat umgerechnet zurück (ungerundet).
        """
        entry = self.current_cost_entry
        return entry.monthly_amount() if entry else None

    def clean(self):
        # Vorgänger (Version 0.8.0): nicht der Vertrag selbst, keine Schleife
        if self.predecessor_id:
            seen = {self.pk} if self.pk else set()
            current = self.predecessor
            while current is not None:
                if current.pk in seen:
                    raise ValidationError({"predecessor": _("A contract cannot follow itself, not even indirectly.")})
                seen.add(current.pk)
                current = current.predecessor
        # Validierung: term_value und term_unit müssen zusammen gesetzt oder leer sein
        if (self.term_value is not None and self.term_unit is None) or \
           (self.term_value is None and self.term_unit is not None):
            raise ValidationError(_("Term and term unit must either both be set or both be empty."))
        # Version 0.13.0: Kündigungsfrist und Verlängerung ebenso
        errors = {}
        if (self.notice_value is None) != (not self.notice_unit):
            errors["notice_value"] = _("Notice period and unit must either both be set or both be empty.")
        if (self.renewal_value is None) != (not self.renewal_unit):
            errors["renewal_value"] = _("Renewal and unit must either both be set or both be empty.")
        if self.renewal_value == 0:
            errors["renewal_value"] = _("The renewal must be at least 1.")
        if errors:
            raise ValidationError(errors)

    def current_term(self, today=None):
        """Laufende Periode mit "kündigen bis" (contracts.terms) oder None."""
        from . import terms

        return terms.current_term(self, today or timezone.localdate())

    def term_end(self, today=None):
        from . import terms

        return terms.term_end(self, today or timezone.localdate())

    def save(self, *args, **kwargs):
        # Vergabe der Nummer und Speichern in einer Transaktion, damit die
        # Sperre erst nach dem Einfügen des Datensatzes freigegeben wird.
        with transaction.atomic():
            if not self.reference:
                self.reference = self._next_reference()
            self.full_clean()  # Validierung aufrufen
            super().save(*args, **kwargs)

    @staticmethod
    def _next_reference():
        """
        Ermittelt die nächste Vertragsnummer im Format YYYY + 4-stelliger Zähler.
        Muss innerhalb einer Transaktion aufgerufen werden.
        """
        # Lokales Datum (Europe/Berlin), damit der Jahreswechsel um Mitternacht gilt
        current_year = timezone.localdate().year

        # Sperre pro Jahr bis zum Ende der Transaktion. Gleichzeitige
        # Speichervorgänge warten hier, auch beim ersten Vertrag eines
        # Jahres (select_for_update würde dann keine Zeile sperren).
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(%s, %s)",
                [REFERENCE_LOCK_ID, current_year],
            )

        # Höchste bisher vergebene Nummer dieses Jahres
        latest_contract = Contract.objects.filter(
            reference__startswith=str(current_year)
        ).order_by('-reference').first()

        if latest_contract:
            new_counter = int(latest_contract.reference[-4:]) + 1
        else:
            # Neuer Zähler für das Jahr
            new_counter = 1

        return f"{current_year}{new_counter:04d}"

    class Meta:
        verbose_name = _("contract")
        verbose_name_plural = _("contracts")


class Document(models.Model):
    """
    Dokument zu einem Vertrag (Version 0.7 beta): hochgeladene Datei oder
    Verweis auf ein Dokument in Paperless-ngx. Rechte folgen dem Vertrag
    wie bei Kosteneinträgen (lesen mit Leserecht, anlegen/ändern/löschen
    mit Bearbeitungsrecht). Ablage und Prüfung: contracts.documents.
    """

    class Source(models.TextChoices):
        UPLOAD = "upload", _("Local")
        PAPERLESS = "paperless", _("Paperless")

    contract = models.ForeignKey(
        Contract, on_delete=models.CASCADE, related_name="documents", verbose_name=_("contract"),
    )
    name = models.CharField(_("name"), max_length=200)
    source = models.CharField(_("source"), max_length=20, choices=Source.choices, default=Source.UPLOAD)
    file = models.FileField(
        _("file"), upload_to=documents.document_upload_to, max_length=documents.MAX_PATH_LENGTH,
        blank=True, validators=[documents.validate_document_file],
    )
    paperless_document_id = models.PositiveIntegerField(
        _("document ID (Paperless)"), null=True, blank=True, validators=[MinValueValidator(1)],
        help_text=_("ID of the document in Paperless-ngx (shown in its address, e.g. /documents/123/details)."),
    )
    notes = models.TextField(_("notes"), blank=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", verbose_name=_("created by"),
    )
    # Version 0.9.0: Übertragung eines Uploads an Paperless (web.paperless_sync)
    SYNC_PENDING = "pending"
    SYNC_FAILED = "failed"
    paperless_sync = models.CharField(
        max_length=10, blank=True, editable=False,
        choices=[(SYNC_PENDING, _("transferring")), (SYNC_FAILED, _("failed"))],
    )
    paperless_sync_task = models.CharField(max_length=100, blank=True, editable=False)
    paperless_sync_error = models.TextField(blank=True, editable=False)
    paperless_sync_started = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = _("document")
        verbose_name_plural = _("documents")
        ordering = ["-created_at", "-id"]
        constraints = [
            # Upload: Datei (seit 0.9.0 optional zusätzlich die ID in Paperless);
            # Paperless: nur die ID, keine Datei
            models.CheckConstraint(
                condition=(models.Q(source="upload") & ~models.Q(file=""))
                | models.Q(source="paperless", paperless_document_id__isnull=False, file=""),
                name="document_source_matches_v2",
            ),
            models.UniqueConstraint(
                fields=["contract", "paperless_document_id"], name="unique_paperless_document_per_contract",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def is_upload(self):
        return self.source == self.Source.UPLOAD

    @property
    def filename(self):
        return posixpath.basename(self.file.name) if self.file else ""

    @property
    def file_size(self):
        """
        Größe der Datei in Bytes (oder None, z. B. wenn sie fehlt).
        """
        if not self.file:
            return None
        try:
            return self.file.size
        except OSError:
            return None

    @property
    def opens_inline(self):
        """
        PDFs und Bilder öffnet der Browser direkt (neuer Tab).
        """
        return bool(self.file) and documents.is_inline(self.file.name)

    @property
    def paperless_url(self):
        """
        Adresse zum Öffnen eines Paperless-Dokuments (oder None): im Modus
        "API" über Priscoma (web.document_views.paperless_document),
        im Modus "Links" in der Weboberfläche von Paperless. Uploads öffnen
        immer die eigene Datei, auch mit Paperless-ID.
        """
        if self.is_upload or not self.paperless_document_id:
            return None
        if paperless.config().api:
            from django.urls import reverse

            return reverse("document_paperless", args=[self.pk])
        return paperless.document_url(self.paperless_document_id)

    @property
    def paperless_web_url(self):
        """Link in die Weboberfläche von Paperless (oder None)."""
        return paperless.document_url(self.paperless_document_id)

    @property
    def can_sync_to_paperless(self):
        """Upload ohne Paperless-ID, der gerade nicht übertragen wird."""
        return (
            self.is_upload and not self.paperless_document_id
            and self.paperless_sync != self.SYNC_PENDING and paperless.config().api
        )

    def clean(self):
        if self.is_upload:
            if not self.file:
                raise ValidationError({"file": _("Please choose a file.")})
        else:
            if self.file:
                raise ValidationError({"file": _("A Paperless document has no file.")})
            if self.paperless_document_id is None:
                raise ValidationError({"paperless_document_id": _("Please enter the document ID from Paperless.")})


class InboxDocument(models.Model):
    """Noch keinem Vertrag zugeordnetes, benutzergebundenes Dokument."""

    class Status(models.TextChoices):
        NEW = "new", _("new")
        ANALYZING = "analyzing", _("analysis running")
        ANALYZED = "analyzed", _("analysis complete")
        ASSIGNED = "assigned", _("assigned")
        ERROR = "error", _("error")

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="inbox_documents",
        verbose_name=_("owner"),
    )
    file = models.FileField(
        _("file"), upload_to=documents.inbox_upload_to, max_length=documents.MAX_PATH_LENGTH,
        blank=True, validators=[documents.validate_inbox_file],
    )
    original_name = models.CharField(_("file name"), max_length=255)
    sha256 = models.CharField(max_length=64, db_index=True)
    status = models.CharField(_("status"), max_length=20, choices=Status.choices, default=Status.NEW)
    analysis_error = models.CharField(max_length=80, blank=True)
    analysis_run_id = models.UUIDField(null=True, blank=True, editable=False)
    analysis_claimed = models.BooleanField(default=False, editable=False)
    analysis_started_at = models.DateTimeField(null=True, blank=True)
    analyzed_at = models.DateTimeField(null=True, blank=True)
    document = models.OneToOneField(
        Document, on_delete=models.CASCADE, null=True, blank=True, related_name="inbox_item",
        verbose_name=_("contract document"),
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        verbose_name = _("inbox document")
        verbose_name_plural = _("inbox documents")
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["owner", "status", "created_at"], name="inbox_owner_status_idx")]
        constraints = [models.CheckConstraint(
            condition=(
                models.Q(status="assigned", document__isnull=False, file="")
                | (~models.Q(status="assigned") & models.Q(document__isnull=True) & ~models.Q(file=""))
            ),
            name="inbox_assigned_matches_document",
        )]

    def __str__(self):
        return self.original_name

    @property
    def filename(self):
        return posixpath.basename(self.file.name) if self.file else ""


class InboxSuggestion(models.Model):
    """Serverseitig validierter KI-Vorschlag, der nie selbst Daten ändert."""

    class Kind(models.TextChoices):
        MATCH = "match", _("possible contract match")
        CONTRACT_FIELD = "contract_field", _("contract change")
        CREATE_CONTRACT = "create_contract", _("new contract")

    class Status(models.TextChoices):
        PENDING = "pending", _("waiting for approval")
        ACCEPTED = "accepted", _("accepted")
        REJECTED = "rejected", _("rejected")
        FAILED = "failed", _("failed")

    inbox_document = models.ForeignKey(
        InboxDocument, on_delete=models.CASCADE, related_name="suggestions", verbose_name=_("inbox document"),
    )
    kind = models.CharField(_("type"), max_length=24, choices=Kind.choices)
    contract = models.ForeignKey(
        Contract, on_delete=models.CASCADE, null=True, blank=True, related_name="inbox_suggestions",
        verbose_name=_("contract"),
    )
    field_name = models.CharField(max_length=40, blank=True)
    previous_value = models.TextField(blank=True)
    proposed_value = models.TextField(blank=True)
    valid_from = models.DateField(null=True, blank=True)
    evidence = models.TextField(blank=True)
    confidence = models.DecimalField(
        max_digits=4, decimal_places=3, null=True, blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(1)],
    )
    data = models.JSONField(default=dict, blank=True)
    status = models.CharField(_("status"), max_length=20, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("inbox suggestion")
        verbose_name_plural = _("inbox suggestions")
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["inbox_document", "status"], name="inbox_suggestion_status_idx")]

    def __str__(self):
        return f"{self.get_kind_display()} ({self.inbox_document_id})"


class CostEntry(models.Model):
    """
    Kosten mit Startdatum
    """
    contract = models.ForeignKey(
        Contract, on_delete=models.CASCADE, related_name='costs', verbose_name=_("contract"),
    )
    amount = models.DecimalField(_("amount"), max_digits=10, decimal_places=2)
    valid_from = models.DateField(_("valid from"))
    payment_interval = models.CharField(
        _("payment interval"),
        max_length=20,
        choices=[
            ('weekly', _('weekly')),
            ('monthly', _('monthly')),
            ('quarterly', _('quarterly')),
            ('yearly', _('yearly')),
        ],
        default='monthly'
    )
    # Version 0.2 beta
    notes = models.TextField(_("notes"), blank=True)
    # Version 0.7 beta: Verweis auf ein Dokument desselben Vertrags
    document = models.ForeignKey(
        Document, on_delete=models.SET_NULL, null=True, blank=True, related_name="cost_entries",
        verbose_name=_("document"), help_text=_("e.g. invoice or notice of a price change"),
    )

    def __str__(self):
        return _("%(contract)s – %(amount)s from %(date)s") % {
            "contract": self.contract.name, "amount": self.amount, "date": self.valid_from,
        }

    def clean(self):
        # Nur Dokumente desselben Vertrags
        if self.document_id and self.contract_id and self.document.contract_id != self.contract_id:
            raise ValidationError({"document": _("The document belongs to another contract.")})

    def monthly_amount(self):
        """
        Berechnet den Betrag auf einen Monat umgerechnet
        """
        if self.payment_interval == 'weekly':
            # 52 Wochen pro Jahr / 12 Monate = ca. 4.3333 Wochen pro Monat  
            return self.amount * 52 / 12
        elif self.payment_interval == 'quarterly':
            # 1 Quartal = 3 Monate
            return self.amount / 3
        elif self.payment_interval == 'yearly':
            # 1 Jahr = 12 Monate
            return self.amount / 12
        else:  # monthly
            return self.amount

    class Meta:
        verbose_name = _("cost entry")
        verbose_name_plural = _("cost entries")
        ordering = ['valid_from']


# Rechte-Tabellen für django-guardian mit direktem Fremdschlüssel je Modell
# ("Direct foreign keys"). Vorteile gegenüber den generischen Tabellen:
# Freigaben werden mit dem Objekt gelöscht, Abfragen sind schneller.

class Reminder(models.Model):
    """
    Erinnerung per E-Mail zu einem Vertrag (Version 0.5 beta), höchstens
    eine pro Vertrag. Rechte folgen dem Vertrag wie bei Kosteneinträgen.

    Versand täglich ab ``remind_on - lead_days`` bis einschließlich
    ``remind_on`` (contracts.reminders). Danach schaltet sich die
    Erinnerung aus und gilt als erledigt (``completed_on``).
    """
    # Version 0.13.0: bis 180 Tage (vorher 60), z. B. für drei Monate Kündigungsfrist
    MAX_LEAD_DAYS = 180
    MAX_INTERVAL_DAYS = 90
    MAX_COUNT = 60

    class Basis(models.TextChoices):
        # Version 0.13.0 (#22): festes Datum oder "kündigen bis" des Vertrags
        DATE = "date", _("Fixed date")
        NOTICE = "notice", _("Notice period of the contract")

    class Reason(models.TextChoices):
        CANCELLATION = "cancellation", _("Cancellation")
        REVIEW = "review", _("Contract review")
        OTHER = "other", _("Other")

    contract = models.OneToOneField(
        Contract, on_delete=models.CASCADE, related_name="reminder", verbose_name=_("contract"),
    )
    enabled = models.BooleanField(_("reminder active"), default=False)
    basis = models.CharField(_("remind about"), max_length=10, choices=Basis.choices, default=Basis.DATE)
    remind_on = models.DateField(_("reminder date"), null=True, blank=True)
    lead_days = models.PositiveSmallIntegerField(
        _("first email"),
        default=7,
        validators=[MaxValueValidator(MAX_LEAD_DAYS)],
        help_text=_("Days before the date."),
    )
    # Version 0.13.0: Abstand und Anzahl; 1 Tag ohne Höchstzahl = täglich bis
    # zum Datum (Verhalten bis 0.12.0)
    interval_days = models.PositiveSmallIntegerField(
        _("then every"), default=1,
        validators=[MinValueValidator(1), MaxValueValidator(MAX_INTERVAL_DAYS)],
        help_text=_("Days between the emails."),
    )
    max_count = models.PositiveSmallIntegerField(
        _("at most"), null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(MAX_COUNT)],
        help_text=_("Number of emails. Empty: until the date."),
    )
    reason = models.CharField(_("reason"), max_length=20, choices=Reason.choices, default=Reason.CANCELLATION)
    note = models.TextField(_("note"), blank=True, help_text=_("Included in the email."))
    recipients = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="contract_reminders", verbose_name=_("recipients"),
    )
    # Intern: Schutz vor doppeltem Versand und Zeitpunkt der Erledigung
    last_sent_on = models.DateField(_("last sent on"), null=True, blank=True, editable=False)
    completed_on = models.DateField(_("completed on"), null=True, blank=True, editable=False)

    class Meta:
        verbose_name = _("reminder")
        verbose_name_plural = _("reminders")

    def __str__(self):
        return f"{self.contract} – {self.get_reason_display()}"

    def target_date(self, today=None):
        """
        Datum, auf das sich die Erinnerung bezieht: das feste Datum oder
        (Version 0.13.0) "kündigen bis" der laufenden Periode. None, wenn es
        keins gibt (Angaben fehlen, Frist ohne Verlängerung vorbei, Vertrag
        gekündigt, Kündigung verschickt oder archiviert).
        """
        if self.basis == self.Basis.DATE:
            return self.remind_on
        contract = self.contract
        if contract.status != Contract.Status.ACTIVE:
            return None
        term = contract.current_term(today or timezone.localdate())
        return term.notice_by if term else None

    def send_dates(self, today=None):
        """
        Versandtage bis zum Datum: erste E-Mail ``lead_days`` vorher, dann alle
        ``interval_days`` Tage, höchstens ``max_count``-mal.
        """
        target = self.target_date(today)
        if target is None:
            return []
        dates = []
        day = target - timedelta(days=self.lead_days)
        while day <= target and (self.max_count is None or len(dates) < self.max_count):
            dates.append(day)
            day += timedelta(days=self.interval_days)
        return dates

    @property
    def send_from(self):
        """Erster Versandtag (oder None ohne Datum)."""
        dates = self.send_dates()
        return dates[0] if dates else None

    def upcoming_dates(self, today=None, limit=5):
        today = today or timezone.localdate()
        return [day for day in self.send_dates(today) if day >= today][:limit]

    def is_due(self, today=None):
        """
        Ob heute eine E-Mail fällig ist (aktiv, heute ein Versandtag, heute
        noch nicht versendet).
        """
        today = today or timezone.localdate()
        return self.enabled and today in self.send_dates(today) and self.last_sent_on != today

    def is_last(self, today=None):
        """Ob ``today`` der letzte Versandtag vor dem Datum ist."""
        today = today or timezone.localdate()
        dates = self.send_dates(today)
        return bool(dates) and dates[-1] == today

    @property
    def status(self):
        """
        "off", "done", "waiting" (Kündigungsfrist ohne Datum, z. B. Vertrag
        gekündigt), "scheduled" (Versand beginnt später) oder "sending".
        """
        if not self.enabled:
            return "done" if self.completed_on else "off"
        dates = self.upcoming_dates(limit=1)
        if not dates:
            return "waiting"
        if timezone.localdate() < dates[0]:
            return "scheduled"
        return "sending"

    @property
    def days_left(self):
        target = self.target_date()
        if target is None:
            return None
        return (target - timezone.localdate()).days

    def clean(self):
        if not self.enabled:
            return
        if self.basis == self.Basis.DATE:
            if self.remind_on is None:
                raise ValidationError({"remind_on": _("Please enter a reminder date.")})
            if self.remind_on < timezone.localdate():
                raise ValidationError({"remind_on": _("The reminder date must not be in the past.")})
        else:
            contract = self.contract
            if not (contract.start_date and contract.term_value and contract.notice_value is not None):
                raise ValidationError({"basis": _(
                    "For this the contract needs a start date, a term and a notice period."
                )})
            if contract.current_term() is None:
                raise ValidationError({"basis": _(
                    "The notice period of this contract has already passed and it does not renew itself."
                )})

    def save(self, *args, **kwargs):
        # Wieder eingeschaltet: nicht mehr erledigt
        if self.enabled:
            self.completed_on = None
        super().save(*args, **kwargs)


class ProviderUserObjectPermission(UserObjectPermissionBase):
    content_object = models.ForeignKey(Provider, on_delete=models.CASCADE)

    class Meta(UserObjectPermissionBase.Meta):
        verbose_name = _("contract partner share (user)")
        verbose_name_plural = _("contract partner shares (users)")


class ProviderGroupObjectPermission(GroupObjectPermissionBase):
    content_object = models.ForeignKey(Provider, on_delete=models.CASCADE)

    class Meta(GroupObjectPermissionBase.Meta):
        verbose_name = _("contract partner share (group)")
        verbose_name_plural = _("contract partner shares (groups)")


class CategoryUserObjectPermission(UserObjectPermissionBase):
    content_object = models.ForeignKey(Category, on_delete=models.CASCADE)

    class Meta(UserObjectPermissionBase.Meta):
        verbose_name = _("category share (user)")
        verbose_name_plural = _("category shares (users)")


class CategoryGroupObjectPermission(GroupObjectPermissionBase):
    content_object = models.ForeignKey(Category, on_delete=models.CASCADE)

    class Meta(GroupObjectPermissionBase.Meta):
        verbose_name = _("category share (group)")
        verbose_name_plural = _("category shares (groups)")


class ConsumerUserObjectPermission(UserObjectPermissionBase):
    content_object = models.ForeignKey(Consumer, on_delete=models.CASCADE)

    class Meta(UserObjectPermissionBase.Meta):
        verbose_name = _("consumer share (user)")
        verbose_name_plural = _("consumer shares (users)")


class ConsumerGroupObjectPermission(GroupObjectPermissionBase):
    content_object = models.ForeignKey(Consumer, on_delete=models.CASCADE)

    class Meta(GroupObjectPermissionBase.Meta):
        verbose_name = _("consumer share (group)")
        verbose_name_plural = _("consumer shares (groups)")


class PaymentMethodUserObjectPermission(UserObjectPermissionBase):
    content_object = models.ForeignKey(PaymentMethod, on_delete=models.CASCADE)

    class Meta(UserObjectPermissionBase.Meta):
        verbose_name = _("payment method share (user)")
        verbose_name_plural = _("payment method shares (users)")


class PaymentMethodGroupObjectPermission(GroupObjectPermissionBase):
    content_object = models.ForeignKey(PaymentMethod, on_delete=models.CASCADE)

    class Meta(GroupObjectPermissionBase.Meta):
        verbose_name = _("payment method share (group)")
        verbose_name_plural = _("payment method shares (groups)")


class ContractUserObjectPermission(UserObjectPermissionBase):
    content_object = models.ForeignKey(Contract, on_delete=models.CASCADE)

    class Meta(UserObjectPermissionBase.Meta):
        verbose_name = _("contract share (user)")
        verbose_name_plural = _("contract shares (users)")


class ContractGroupObjectPermission(GroupObjectPermissionBase):
    content_object = models.ForeignKey(Contract, on_delete=models.CASCADE)

    class Meta(GroupObjectPermissionBase.Meta):
        verbose_name = _("contract share (group)")
        verbose_name_plural = _("contract shares (groups)")


def total_current_costs(contracts):
    """
    Summiert die aktuellen Kosten der übergebenen Verträge.

    Grundlage ist der auf einen Monat umgerechnete Betrag jedes Vertrags.
    Verträge ohne aktuell gültigen Kosteneintrag und archivierte Verträge
    (Version 0.7.0) zählen nicht mit. Gibt ein Dict mit 'monthly', 'yearly' (beide auf 2 Nachkommastellen
    gerundet) und 'count' (Anzahl der Verträge mit Kosten) zurück.
    """
    monthly_sum = Decimal('0')
    count = 0
    for contract in contracts:
        if contract.is_archived:
            continue
        monthly = contract.current_monthly_cost
        if monthly is not None:
            monthly_sum += monthly
            count += 1

    # Erst am Ende runden, damit sich Rundungsfehler nicht aufsummieren
    return {
        'monthly': monthly_sum.quantize(CENT, rounding=ROUND_HALF_UP),
        'yearly': (monthly_sum * 12).quantize(CENT, rounding=ROUND_HALF_UP),
        'count': count,
    }


class ContractReportSubscription(models.Model):
    """Persönliche Einstellungen für den wöchentlichen Vertragsbericht."""

    WEEKDAYS = [
        (0, _("Monday")), (1, _("Tuesday")), (2, _("Wednesday")), (3, _("Thursday")),
        (4, _("Friday")), (5, _("Saturday")), (6, _("Sunday")),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="contract_report_subscription",
        verbose_name=_("user"),
    )
    enabled = models.BooleanField(_("weekly report email subscription"), default=False)
    ai_configuration = models.ForeignKey(
        "web.AIConfiguration", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="contract_report_subscriptions", verbose_name=_("AI configuration for reports"),
    )
    profile_was_selected = models.BooleanField(default=False, editable=False)
    profile_name = models.CharField(max_length=200, blank=True, editable=False)
    summary_prompt = models.TextField(
        _("AI report prompt"), blank=True,
        help_text=_("Personal instructions for the AI summary. Leave empty to use the default."),
        validators=[MaxLengthValidator(4000)],
    )
    lookahead_days = models.PositiveSmallIntegerField(
        _("days to look ahead for cancellation deadlines"), default=30,
        validators=[MinValueValidator(1), MaxValueValidator(365)],
    )
    weekday = models.PositiveSmallIntegerField(_("report weekday"), choices=WEEKDAYS, default=0)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        verbose_name = _("contract report subscription")
        verbose_name_plural = _("contract report subscriptions")

    def clean(self):
        super().clean()
        if self.ai_configuration_id and self.ai_configuration.kind != "llm":
            raise ValidationError({"ai_configuration": _("Choose a language-model profile.")})

    def save(self, *args, **kwargs):
        if self.ai_configuration_id:
            self.profile_was_selected = True
            self.profile_name = self.ai_configuration.name
        super().save(*args, **kwargs)


class WeeklyContractReport(models.Model):
    """Benutzerspezifischer Bericht; Vertragsdaten bleiben nach Vertrag getrennt."""

    class Status(models.TextChoices):
        QUEUED = "queued", _("queued")
        RUNNING = "running", _("running")
        DONE = "done", _("done")
        ERROR = "error", _("error")

    class EmailStatus(models.TextChoices):
        NONE = "none", _("not requested")
        PENDING = "pending", _("pending")
        SENDING = "sending", _("sending")
        SENT = "sent", _("sent")
        FAILED = "failed", _("failed")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="weekly_contract_reports",
        verbose_name=_("user"),
    )
    status = models.CharField(_("status"), max_length=12, choices=Status.choices, default=Status.QUEUED)
    period_start = models.DateField(_("report period starts"))
    period_end = models.DateField(_("report period ends"))
    scheduled = models.BooleanField(default=False, editable=False)
    week_key = models.DateField(null=True, blank=True, editable=False)
    lookahead_days = models.PositiveSmallIntegerField(default=30)
    ai_configuration = models.ForeignKey(
        "web.AIConfiguration", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="weekly_contract_reports", verbose_name=_("AI configuration"),
    )
    profile_was_selected = models.BooleanField(default=False)
    profile_name = models.CharField(max_length=200, blank=True)
    summary_prompt = models.TextField(blank=True)
    provider = models.CharField(max_length=20, blank=True)
    model = models.CharField(max_length=200, blank=True)
    source_contract_ids = models.JSONField(default=list, blank=True)
    data = models.JSONField(default=dict, blank=True)
    summary = models.TextField(blank=True)
    summary_error = models.TextField(blank=True)
    error = models.TextField(blank=True)
    email_status = models.CharField(
        _("email status"), max_length=12, choices=EmailStatus.choices, default=EmailStatus.NONE,
    )
    email_attempts = models.PositiveSmallIntegerField(default=0)
    email_started_at = models.DateTimeField(null=True, blank=True)
    email_sent_at = models.DateTimeField(null=True, blank=True)
    email_error = models.TextField(blank=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("weekly contract report")
        verbose_name_plural = _("weekly contract reports")
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["user", "status"], name="c_report_user_status_idx")]
        constraints = [models.UniqueConstraint(
            fields=["user", "week_key"], condition=models.Q(scheduled=True),
            name="unique_scheduled_contract_report_week",
        )]

    def __str__(self):
        return f"{self.user}: {self.period_start} – {self.period_end}"
