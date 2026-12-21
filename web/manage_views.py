"""
Bereich Administration im Frontend (Version 0.6 beta) unter /manage/.

- Benutzer und Gruppen: Administratoren (Gruppe "Administratoren") und
  Superuser, mit den Grenzen aus contracts.permissions.
- Eigentum übertragen und Erinnerungs-Übersicht: nur Superuser.
- System: Version, Worker, E-Mail, SSO; Test-E-Mail an sich selbst.
- Backup und Import (0.9 beta): nur Superuser, Logik in contracts.backup.
- KI-Einstellungen (0.3.0): nur Superuser, mit Test der eingegebenen Werte.
- E-Mail und Single Sign-on (0.4.0): nur Superuser, jeweils mit Test.
Ohne Recht gibt es 403. Das Django-Backend (/admin/) bleibt Superusern
vorbehalten.
"""

import logging
import tempfile
import uuid
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, logout
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.models import Group
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.text import capfirst
from django.utils.http import urlsafe_base64_encode
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.generic import TemplateView

from contracts import backup
from contracts import permissions as perms
from contracts.apps import ensure_reminder_schedule
from contracts.mail import build_mail, link_url, user_language
from contracts.models import Contract, Reminder

from . import site_config, update_check
from .mail_backend import smtp_backend
from .manage_forms import (
    AIConfigurationForm, AISettingsForm, BackupUploadForm, EmailSettingsForm, GroupForm, PaperlessSettingsForm, SiteSettingsForm,
    SSOSettingsForm,
    TransferOwnershipForm, UserForm,
)
from .models import AIConfiguration, SiteSettings
from assistant.models import AITestJob

logger = logging.getLogger(__name__)
User = get_user_model()


# --- Gemeinsame Bausteine -----------------------------------------------------

class ManageMixin(LoginRequiredMixin):
    """
    Prüft das globale Recht ``required`` = (Aktion, Modell), z. B.
    ("change", "user"). ``superuser_only`` für Bereiche nur für Superuser.
    """
    required = ("view", "user")
    superuser_only = False

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if self.superuser_only:
            allowed = request.user.is_active and request.user.is_superuser
        else:
            allowed = perms.can_manage(request.user, *self.required)
        if not allowed:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


def send_account_mail(request, user):
    """
    Einladung (noch nie angemeldet oder kein lokales Passwort) bzw. Link zum
    Zurücksetzen des Passworts. Link 7 Tage gültig (PASSWORD_RESET_TIMEOUT).
    Gibt den Namen der Vorlage zurück.
    """
    name = "invitation" if user.last_login is None or not user.has_usable_password() else "password_reset"
    path = reverse("password_reset_confirm", kwargs={
        "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
        "token": default_token_generator.make_token(user),
    })
    context = {"user": user, "reset_url": link_url(path, request.build_absolute_uri("/")), "invited_by": request.user}
    build_mail(name, context, [user.email], user_language(user)).send()
    return name


def user_badges(user):
    """
    Kennzeichen eines Benutzers für Listen und Detailseite.
    """
    group_names = {group.name for group in user.groups.all()}
    return {
        "superuser": user.is_superuser,
        "administrator": perms.GROUP_ADMINS in group_names,
        "inactive": not user.is_active,
        "never_logged_in": user.last_login is None,
        "sso_only": not user.has_usable_password(),
    }


# --- Benutzer -----------------------------------------------------------------

class UserListView(ManageMixin, TemplateView):
    template_name = "web/manage/users/list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        q = self.request.GET.get("q", "").strip()
        users = User.objects.prefetch_related("groups").order_by("username")
        if q:
            users = users.filter(
                Q(username__icontains=q) | Q(first_name__icontains=q)
                | Q(last_name__icontains=q) | Q(email__icontains=q)
            )
        # Anzahl eigener Objekte je Benutzer über alle Modelle
        totals = {}
        for model in perms.owned_models():
            for row in model.objects.values("owner").annotate(total=Count("pk")):
                totals[row["owner"]] = totals.get(row["owner"], 0) + row["total"]
        context.update({
            "q": q,
            "rows": [
                {
                    "user": user,
                    "badges": user_badges(user),
                    "groups": [g.name for g in user.groups.all() if g.name != perms.GROUP_ALL],
                    "objects": totals.get(user.pk, 0),
                }
                for user in users
            ],
            "can_add": perms.can_manage(self.request.user, "add", "user"),
        })
        return context


class UserCreateView(ManageMixin, View):
    required = ("add", "user")
    template_name = "web/manage/users/form.html"

    def get(self, request):
        return render(request, self.template_name, {"form": UserForm(actor=request.user)})

    def post(self, request):
        form = UserForm(request.POST, actor=request.user)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form})
        user = form.save()
        messages.success(request, _("The user “%(name)s” has been created.") % {"name": user.get_username()})
        if form.cleaned_data.get("send_invitation"):
            notify_account_mail(request, user)
        return redirect("manage_user_detail", pk=user.pk)


def notify_account_mail(request, user):
    """
    Schickt Einladung bzw. Reset-Link und meldet das Ergebnis.
    """
    try:
        name = send_account_mail(request, user)
    except Exception:
        logger.exception("E-Mail an %s konnte nicht verschickt werden", user)
        messages.error(request, _("The email could not be sent. Please check the email settings under System."))
        return
    if name == "invitation":
        messages.success(request, _("An invitation has been sent to %(email)s.") % {"email": user.email})
    else:
        messages.success(request, _("A link to reset the password has been sent to %(email)s.") % {"email": user.email})


class UserObjectMixin(ManageMixin):
    def get_user(self, pk):
        return get_object_or_404(User, pk=pk)


class UserDetailView(UserObjectMixin, View):
    template_name = "web/manage/users/detail.html"

    def get(self, request, pk):
        target = self.get_user(pk)
        actor = request.user
        counts = perms.owned_object_counts(target)
        return render(request, self.template_name, {
            "target": target,
            "badges": user_badges(target),
            "groups": [g.name for g in target.groups.order_by("name")],
            "counts": counts,
            "owns_objects": any(counts.values()),
            "can_edit": perms.can_edit_user(actor, target),
            "can_change_status": perms.can_change_status(actor, target),
            "can_delete": perms.can_delete_user(actor, target),
            "can_transfer": actor.is_superuser and any(counts.values()),
        })


class UserUpdateView(UserObjectMixin, View):
    required = ("change", "user")
    template_name = "web/manage/users/form.html"

    def get_target(self, request, pk):
        target = self.get_user(pk)
        if not perms.can_edit_user(request.user, target):
            raise PermissionDenied
        return target

    def get(self, request, pk):
        target = self.get_target(request, pk)
        return render(request, self.template_name, {"form": UserForm(instance=target, actor=request.user), "target": target})

    def post(self, request, pk):
        target = self.get_target(request, pk)
        form = UserForm(request.POST, instance=target, actor=request.user)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form, "target": target})
        form.save()
        messages.success(request, _("The user has been saved."))
        return redirect("manage_user_detail", pk=target.pk)


class UserMailView(UserObjectMixin, View):
    """
    Einladung bzw. Link zum Zurücksetzen des Passworts erneut schicken.
    """
    required = ("change", "user")

    def post(self, request, pk):
        target = self.get_user(pk)
        if not perms.can_edit_user(request.user, target):
            raise PermissionDenied
        if not target.email:
            messages.error(request, _("The user has no email address."))
        elif not target.is_active:
            messages.error(request, _("The user is deactivated."))
        else:
            notify_account_mail(request, target)
        return redirect("manage_user_detail", pk=target.pk)


class UserActiveView(UserObjectMixin, View):
    """
    Benutzer deaktivieren oder wieder aktivieren (nicht das eigene Konto).
    """
    required = ("change", "user")

    def post(self, request, pk):
        target = self.get_user(pk)
        if not perms.can_change_status(request.user, target):
            raise PermissionDenied
        target.is_active = not target.is_active
        target.save(update_fields=["is_active"])
        if target.is_active:
            messages.success(request, _("The user has been activated."))
        else:
            messages.success(request, _("The user has been deactivated and can no longer sign in."))
        return redirect("manage_user_detail", pk=target.pk)


class UserDeleteView(UserObjectMixin, View):
    required = ("delete", "user")
    template_name = "web/manage/users/confirm_delete.html"

    def get_target(self, request, pk):
        target = self.get_user(pk)
        if not perms.can_delete_user(request.user, target):
            raise PermissionDenied
        return target

    def get(self, request, pk):
        return render(request, self.template_name, {"target": self.get_target(request, pk)})

    def post(self, request, pk):
        target = self.get_target(request, pk)
        name = target.get_username()
        target.delete()
        messages.success(request, _("The user “%(name)s” has been deleted.") % {"name": name})
        return redirect("manage_user_list")


class UserTransferView(UserObjectMixin, View):
    """
    Alle Objekte eines Benutzers an einen anderen übertragen (nur Superuser).
    """
    superuser_only = True
    template_name = "web/manage/users/transfer.html"

    def get(self, request, pk):
        target = self.get_user(pk)
        return render(request, self.template_name, {
            "target": target, "form": TransferOwnershipForm(from_user=target),
            "counts": perms.owned_object_counts(target),
        })

    def post(self, request, pk):
        target = self.get_user(pk)
        form = TransferOwnershipForm(request.POST, from_user=target)
        if not form.is_valid():
            return render(request, self.template_name, {
                "target": target, "form": form, "counts": perms.owned_object_counts(target),
            })
        new_owner = form.cleaned_data["new_owner"]
        counts = perms.transfer_all_ownership(target, new_owner, keep_access=form.cleaned_data["keep_access"])
        messages.success(request, _("%(count)s objects have been transferred to %(name)s.") % {
            "count": sum(counts.values()), "name": new_owner.get_username(),
        })
        return redirect("manage_user_detail", pk=target.pk)


# --- Gruppen ------------------------------------------------------------------

def group_share_counts():
    """
    Anzahl der Freigaben (Objekte) je Gruppe über alle Modelle.
    """
    from contracts.models import (
        CategoryGroupObjectPermission, ConsumerGroupObjectPermission,
        ContractGroupObjectPermission, ProviderGroupObjectPermission,
    )

    totals = {}
    for model in (
        ContractGroupObjectPermission, ProviderGroupObjectPermission,
        CategoryGroupObjectPermission, ConsumerGroupObjectPermission,
    ):
        rows = model.objects.values("group").annotate(objects=Count("content_object", distinct=True))
        for row in rows:
            totals[row["group"]] = totals.get(row["group"], 0) + row["objects"]
    return totals


class GroupListView(ManageMixin, TemplateView):
    required = ("view", "group")
    template_name = "web/manage/groups/list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        actor = self.request.user
        shares = group_share_counts()
        can_change = perms.can_manage(actor, "change", "group")
        groups = Group.objects.annotate(members=Count("user", filter=Q(user__is_active=True))).order_by("name")
        context.update({
            "rows": [
                {
                    "group": group, "members": group.members, "shares": shares.get(group.pk, 0),
                    "protected": group.name in perms.PROTECTED_GROUPS,
                    "editable": can_change and group_is_editable(actor, group),
                }
                for group in groups
            ],
            "can_add": perms.can_manage(self.request.user, "add", "group"),
            "can_change": perms.can_manage(self.request.user, "change", "group"),
        })
        return context


def group_is_editable(actor, group):
    """
    "Alle" pflegt sich selbst, "Administratoren" nur durch Superuser.
    """
    if group.name == perms.GROUP_ALL:
        return False
    return group.name != perms.GROUP_ADMINS or actor.is_superuser


def check_group_editable(actor, group):
    if not group_is_editable(actor, group):
        raise PermissionDenied


class GroupFormView(ManageMixin, View):
    """
    Gruppe anlegen (ohne pk) oder bearbeiten (mit pk).
    """
    template_name = "web/manage/groups/form.html"

    def dispatch(self, request, *args, **kwargs):
        self.required = ("change", "group") if "pk" in kwargs else ("add", "group")
        return super().dispatch(request, *args, **kwargs)

    def get_group(self, request, pk):
        if pk is None:
            return Group()
        group = get_object_or_404(Group, pk=pk)
        check_group_editable(request.user, group)
        return group

    def context(self, form, group):
        return {
            "form": form, "group": group,
            "can_delete": group.pk and group.name not in perms.PROTECTED_GROUPS
            and perms.can_manage(self.request.user, "delete", "group"),
        }

    def get(self, request, pk=None):
        group = self.get_group(request, pk)
        return render(request, self.template_name, self.context(GroupForm(instance=group, actor=request.user), group))

    def post(self, request, pk=None):
        group = self.get_group(request, pk)
        form = GroupForm(request.POST, instance=group, actor=request.user)
        if not form.is_valid():
            return render(request, self.template_name, self.context(form, group))
        form.save()
        messages.success(request, _("The group “%(name)s” has been saved.") % {"name": group.name})
        return redirect("manage_group_list")


class GroupDeleteView(ManageMixin, View):
    required = ("delete", "group")
    template_name = "web/manage/groups/confirm_delete.html"

    def get_group(self, pk):
        group = get_object_or_404(Group, pk=pk)
        if group.name in perms.PROTECTED_GROUPS:
            raise PermissionDenied
        return group

    def get(self, request, pk):
        group = self.get_group(pk)
        return render(request, self.template_name, {"group": group, "shares": group_share_counts().get(group.pk, 0)})

    def post(self, request, pk):
        group = self.get_group(pk)
        name = group.name
        group.delete()
        messages.success(request, _("The group “%(name)s” has been deleted.") % {"name": name})
        return redirect("manage_group_list")


# --- Erinnerungen (nur Superuser) ---------------------------------------------

class ReminderOverviewView(ManageMixin, TemplateView):
    superuser_only = True
    template_name = "web/manage/reminders.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        show_all = self.request.GET.get("show") == "all"
        reminders = (
            Reminder.objects.select_related("contract__provider")
            .prefetch_related("recipients")
            .order_by("-enabled", "remind_on", "pk")
        )
        if not show_all:
            reminders = reminders.filter(enabled=True)
        context.update({"reminders": reminders, "show_all": show_all})
        return context


# --- System -------------------------------------------------------------------

class SystemView(ManageMixin, View):
    """
    Version, Worker, E-Mail-Einstellungen (ohne Passwort), SSO. Test-E-Mail
    an die eigene Adresse. Seit 0.7 beta: Beschriftung der SSO-Schaltfläche
    (web.SiteSettings).
    """
    template_name = "web/manage/system.html"

    def worker_status(self):
        from django_q.models import Failure, Schedule, Success

        from contracts.apps import REMINDER_SCHEDULE_NAME

        schedule = Schedule.objects.filter(name=REMINDER_SCHEDULE_NAME).first()
        last_success = Success.objects.filter(func="contracts.tasks.send_due_reminders").order_by("-stopped").first()
        week_ago = timezone.now() - timedelta(days=7)
        return {
            "next_run": schedule.next_run if schedule else None,
            "last_success": last_success,
            # Seit dem Fix nur Zähler (dict); ältere Läufe haben einen Text
            "last_result": last_success.result if last_success and isinstance(last_success.result, dict) else None,
            # Mehr als gut einen Tag ohne Lauf: Worker vermutlich aus
            "stale": last_success is None or last_success.stopped < timezone.now() - timedelta(hours=26),
            "recent_failures": Failure.objects.filter(stopped__gte=week_ago).count(),
        }

    def context(self, settings_form=None):
        from assistant.config import current

        ai = current()
        mail = site_config.mail()
        sso = site_config.sso()
        return {
            "settings_form": settings_form or SiteSettingsForm(instance=SiteSettings.load()),
            "version": settings.APP_VERSION,
            "legacy_image": settings.PRISCOMA_LEGACY_IMAGE,
            # Version 0.8.0: ALLOWED_HOSTS ist optional, aber empfohlen
            "allowed_hosts_set": getattr(settings, "ALLOWED_HOSTS_SET", True),
            "update": self.update_info() if self.request.user.is_superuser else None,
            "worker": self.worker_status(),
            "email": {
                "smtp": mail.smtp,
                "host": mail.host,
                "port": mail.port,
                "security": mail.security_label,
                "user": mail.user,
                "sender": mail.sender,
            },
            "app_base_url": mail.base_url,
            "sso": {
                "enabled": sso.enabled,
                "base_url": sso.base_url,
                "create_users": sso.create_users,
            },
            "ai": {
                "enabled": ai.enabled,
                "provider": ai.provider,
                "model": ai.model,
                "base_url": ai.base_url,
                "users": User.objects.filter(is_active=True, groups__name=perms.GROUP_AI).count(),
            },
            "reminder_time": site_config.reminder_time(),
            "counts": {
                "users": User.objects.filter(is_active=True).count(),
                "contracts": Contract.objects.count(),
                "reminders": Reminder.objects.filter(enabled=True).count(),
            },
        }

    def get(self, request):
        return render(request, self.template_name, self.context())

    def update_info(self):
        """Stand der Update-Prüfung für Superuser (kein Zugriff auf das Netz)."""
        site = SiteSettings.load()
        return {
            "enabled": site.update_check,
            "installed": settings.APP_VERSION,
            "latest": site.latest_version,
            "checked_at": site.update_checked_at,
            "available": update_check.newer_than_installed(site.latest_version),
            "release_url": update_check.release_url(site.latest_version) if site.latest_version else "",
            "releases_url": update_check.RELEASES_URL,
        }

    def post_update_check(self, request, action):
        """Update-Prüfung ein-/ausschalten oder sofort ausführen (nur Superuser)."""
        if not request.user.is_superuser:
            raise PermissionDenied
        site = SiteSettings.load()
        if action == "update_check_now":
            if not site.update_check:
                messages.error(request, _("The update check is switched off."))
            elif update_check.check():
                messages.success(request, _("The update check is done."))
            else:
                messages.error(request, _("GitHub could not be reached. Please try again later."))
        else:
            site.update_check = action == "update_check_on"
            site.save(update_fields=["update_check"])
            messages.success(request, _("The update check has been switched on.") if site.update_check
                             else _("The update check has been switched off."))
        return redirect("manage_system")

    def post(self, request):
        action = request.POST.get("action")
        if action in ("update_check_on", "update_check_off", "update_check_now"):
            return self.post_update_check(request, action)
        if action == "settings":
            form = SiteSettingsForm(request.POST, instance=SiteSettings.load())
            if not form.is_valid():
                return render(request, self.template_name, self.context(settings_form=form))
            form.save()
            messages.success(request, _("The settings have been saved."))
            return redirect("manage_system")
        # Test-E-Mail an die eigene Adresse
        if not request.user.email:
            messages.error(request, _("Please enter your email address under Settings first."))
        else:
            try:
                build_mail("test", {"user": request.user}, [request.user.email], user_language(request.user)).send()
            except Exception as error:
                logger.exception("Test-E-Mail fehlgeschlagen")
                messages.error(request, _("The test email could not be sent: %(error)s") % {"error": error})
            else:
                messages.success(request, _("A test email has been sent to %(email)s.") % {"email": request.user.email})
        return redirect("manage_system")


# --- KI-Einstellungen (nur Superuser, 0.3.0) -----------------------------------

class AISettingsView(ManageMixin, View):
    """
    Anbieter, Modell, Adresse, API-Schlüssel und System-Prompt des
    KI-Assistenten. Gespeichert wird in web.SiteSettings; leere Felder
    gelten als "Wert aus der .env" (assistant.config).

    "Testen" prüft die eingegebenen Werte, ohne sie zu speichern
    (assistant.selftest). Die Prüfschritte laufen einzeln im Hintergrund-
    Worker, damit langsame lokale Modelle nicht an Webserver-Zeitlimits
    scheitern.
    """
    superuser_only = True
    template_name = "web/manage/ai.html"
    def form(self, data=None):
        return AISettingsForm(data, instance=SiteSettings.load())

    def context(self, form, results=None, profile_form=None, request=None):
        from assistant import config as ai_config
        from assistant import selftest
        from assistant.agent import fixed_rules
        from .models import ChatGPTAuthFlow, ChatGPTConnection

        profile_id = request.GET.get("edit_profile") if request else None
        test_job = None
        test_job_results = []
        test_job_id = request.GET.get("test_job") if request else None
        if test_job_id:
            try:
                test_job_id = uuid.UUID(test_job_id)
            except (TypeError, ValueError):
                test_job_id = None
            test_job = AITestJob.objects.filter(pk=test_job_id, user=request.user).first() if test_job_id else None
            if test_job and self.refresh_test_job(test_job):
                test_job_results = [selftest.StepResult(**item) for item in test_job.results]
            elif test_job:
                test_job = None
        if profile_form is None:
            profile = AIConfiguration.objects.filter(pk=profile_id).first() if profile_id else None
            profile_form = AIConfigurationForm(instance=profile)
        connection = ChatGPTConnection.objects.filter(owner__isnull=True).first()
        flow_id = request.session.get("chatgpt_auth_flow") if request else None
        flow = ChatGPTAuthFlow.objects.filter(
            pk=flow_id, user=request.user, expires_at__gt=timezone.now(),
        ).first() if flow_id else None
        authorize_url = request.session.get("chatgpt_authorize_url") if flow else ""

        return {
            "form": form,
            "profile_form": profile_form,
            "ai_configurations": AIConfiguration.objects.all(),
            "results": results,
            "test_job": test_job,
            "test_job_results": test_job_results,
            "test_job_step_label": selftest.step_label(test_job.current_step) if test_job and test_job.current_step else "",
            "current": ai_config.current(),
            "fixed_rules": fixed_rules("German", "documents"),
            "custom_prompt": bool(form.instance.ai_system_prompt),
            "ai_group": Group.objects.filter(name=perms.GROUP_AI).first(),
            "ai_users": User.objects.filter(is_active=True, groups__name=perms.GROUP_AI).count(),
            "chatgpt_connection": connection,
            "chatgpt_authorize_url": authorize_url,
            "chatgpt_flow_id": flow.pk if flow else "",
            "chatgpt_models": connection.models_available if connection and connection.has_tokens else [],
        }

    def get(self, request):
        AITestJob.objects.filter(expires_at__lte=timezone.now()).delete()
        test_job_id = request.GET.get("test_job")
        if test_job_id and request.htmx:
            try:
                test_job_id = uuid.UUID(test_job_id)
            except (TypeError, ValueError):
                test_job_id = None
            job = AITestJob.objects.filter(pk=test_job_id, user=request.user).first() if test_job_id else None
            if job:
                from assistant import selftest
                if not self.refresh_test_job(job):
                    return render(request, "web/manage/_ai_test.html", {"test_job_missing": True})
                return render(request, "web/manage/_ai_test.html", {
                    "test_job": job,
                    "test_job_results": [selftest.StepResult(**item) for item in job.results],
                    "test_job_step_label": selftest.step_label(job.current_step) if job.current_step else "",
                })
            return render(request, "web/manage/_ai_test.html", {"test_job_missing": True})
        context = self.context(self.form(), request=request)
        if not context["chatgpt_authorize_url"] and request.session.get("chatgpt_auth_flow"):
            request.session.pop("chatgpt_auth_flow", None)
            request.session.pop("chatgpt_authorize_url", None)
        return render(request, self.template_name, context)

    @staticmethod
    def refresh_test_job(job):
        """Löscht abgelaufene Geheimnisse und beendet hängen gebliebene Workerläufe."""
        if job.expires_at <= timezone.now():
            job.delete()
            return False
        elif job.status in {AITestJob.Status.QUEUED, AITestJob.Status.RUNNING} and job.updated_at < timezone.now() - timedelta(minutes=6):
            job.status = AITestJob.Status.ERROR
            job.encrypted_config = ""
            job.results.append({"step": job.current_step or "connection", "status": "failed",
                                "detail": str(_("The background worker did not finish this step. Check that the worker is running and try again."))})
            job.current_step = ""
            job.save(update_fields=["status", "encrypted_config", "results", "current_step", "updated_at"])
        return True

    def post(self, request):
        action = request.POST.get("action")
        from assistant import chatgpt_auth

        if action == "start_chatgpt_auth":
            flow, authorize_url = chatgpt_auth.start_instance_flow(request.user)
            request.session["chatgpt_auth_flow"] = str(flow.pk)
            request.session["chatgpt_authorize_url"] = authorize_url
            return redirect("manage_ai")
        if action == "fetch_models":
            provider = request.POST.get("provider", "")
            base_url = request.POST.get("base_url", "").strip().rstrip("/")
            api_key = request.POST.get("api_key", "")
            if provider not in {"openai", "ollama", "mistral", "anthropic"}:
                return JsonResponse({"error": str(_("Model discovery is not available for this provider."))}, status=400)
            try:
                from django.core.validators import URLValidator
                if base_url:
                    URLValidator(schemes=["http", "https"])(base_url)
                if provider == "anthropic":
                    import anthropic
                    client = anthropic.Anthropic(api_key=api_key or "none", base_url=base_url or None,
                                                 timeout=8, max_retries=0)
                    models = [item.id for item in client.models.list(limit=100)]
                else:
                    import openai
                    defaults = {"ollama": "http://host.docker.internal:11434/v1",
                                "mistral": "https://api.mistral.ai/v1"}
                    client = openai.OpenAI(api_key=api_key or "none", base_url=base_url or defaults.get(provider),
                                           timeout=8, max_retries=0)
                    models = [item.id for item in client.models.list()]
                models = sorted({str(item)[:200] for item in models if item})[:500]
                return JsonResponse({"models": models})
            except Exception:
                # Provider exceptions may contain a URL or request details; never return them to the browser.
                return JsonResponse({"error": str(_("Could not load models. Check the API address and credentials, or enter the model manually."))}, status=502)
        if action == "finish_chatgpt_auth":
            flow_id = request.POST.get("flow_id", "")
            if not flow_id or flow_id != request.session.get("chatgpt_auth_flow"):
                messages.error(request, _("This sign-in does not belong to this browser session. Start again."))
                return redirect("manage_ai")
            try:
                chatgpt_auth.finish_instance_flow(flow_id, request.user, request.POST.get("callback_url", ""))
                messages.success(request, _("ChatGPT is connected. Choose a suitable model in the AI configuration list."))
                request.session.pop("chatgpt_auth_flow", None)
                request.session.pop("chatgpt_authorize_url", None)
            except chatgpt_auth.ChatGPTAuthError as error:
                messages.error(request, str(error))
                if error.code != "wrong_url":
                    request.session.pop("chatgpt_auth_flow", None)
                    request.session.pop("chatgpt_authorize_url", None)
            return redirect("manage_ai")
        if action == "disconnect_chatgpt":
            chatgpt_auth.sign_out_instance()
            request.session.pop("chatgpt_auth_flow", None)
            request.session.pop("chatgpt_authorize_url", None)
            messages.success(request, _("ChatGPT has been disconnected and its tokens were deleted."))
            return redirect("manage_ai")

        if action == "save_profile":
            profile_id = request.POST.get("profile_id")
            instance = AIConfiguration.objects.filter(pk=profile_id).first() if profile_id else None
            profile_form = AIConfigurationForm(request.POST, instance=instance)
            if profile_form.is_valid():
                previous_kind = instance.kind if instance else None
                was_default = instance.is_default if instance else False
                with transaction.atomic():
                    profile = profile_form.save(commit=False)
                    if profile.is_default:
                        AIConfiguration.objects.filter(kind=profile.kind, is_default=True).exclude(pk=profile.pk).update(
                            is_default=False,
                        )
                    elif not AIConfiguration.objects.filter(kind=profile.kind, is_default=True).exclude(
                            pk=profile.pk).exists():
                        profile.is_default = True
                    profile.save()
                    profile_form.save_m2m()
                    if was_default and previous_kind != profile.kind:
                        self.assign_default(previous_kind)
                messages.success(request, _("The AI configuration has been saved."))
                return redirect("manage_ai")
            return render(request, self.template_name, self.context(self.form(), profile_form=profile_form,
                                                                    request=request))
        if action == "set_default_profile":
            profile = get_object_or_404(AIConfiguration, pk=request.POST.get("profile_id"))
            with transaction.atomic():
                AIConfiguration.objects.filter(kind=profile.kind, is_default=True).update(is_default=False)
                profile.is_default = True
                profile.save(update_fields=["is_default"])
            messages.success(request, _("The default AI configuration has been changed."))
            return redirect("manage_ai")
        if action == "delete_profile":
            with transaction.atomic():
                profile = AIConfiguration.objects.filter(pk=request.POST.get("profile_id")).first()
                if profile:
                    kind, was_default = profile.kind, profile.is_default
                    profile.delete()
                    if was_default:
                        self.assign_default(kind)
            messages.success(request, _("The AI configuration has been removed."))
            return redirect("manage_ai")
        if action == "reset_prompt":
            site_settings = SiteSettings.load()
            site_settings.ai_system_prompt = ""
            site_settings.save(update_fields=["ai_system_prompt"])
            messages.success(request, _("The system prompt has been reset to the default."))
            return redirect("manage_ai")
        form = self.form(request.POST)
        if action == "test":
            return self.test(request, form)
        if not form.is_valid():
            return render(request, self.template_name, self.context(form, request=request))
        legacy = any(name in request.POST for name in ("ai_model", "reader_model", "ai_provider"))
        if legacy:
            self.save_legacy_profiles(form)
        form.save()
        messages.success(request, _("The settings have been saved."))
        return redirect("manage_ai")

    @staticmethod
    def save_legacy_profiles(form):
        """Nimmt noch eingehende alte Einstellungsformulare an und überführt sie in Profile."""
        data, settings_row = form.cleaned_data, form.instance
        for field in ("ai_provider", "ai_model", "ai_base_url", "reader_provider", "reader_model",
                      "reader_base_url", "reader_kind"):
            setattr(settings_row, field, data.get(field) or ("vision" if field == "reader_kind" else ""))
        if data.get("api_key"):
            settings_row.ai_api_key = data["api_key"]
        elif data.get("clear_api_key"):
            settings_row.ai_api_key = ""
        if data.get("reader_key"):
            settings_row.reader_api_key = data["reader_key"]
        elif data.get("clear_reader_key"):
            settings_row.reader_api_key = ""
        settings_row.save()

        def persist(kind, provider, model, base_url, key, reader_kind="vision", clear_key=False):
            if not model:
                return
            profile = AIConfiguration.objects.filter(kind=kind, is_default=True).first()
            if profile is None:
                profile = AIConfiguration(kind=kind, is_default=True, name=(
                    _("Default document AI") if kind == AIConfiguration.Kind.DOCUMENT else _("Default language model")
                ))
            profile.provider, profile.model, profile.base_url = provider or "openai", model, base_url or ""
            if key or clear_key:
                profile.api_key = key
            profile.reader_kind = reader_kind or "vision"
            profile.save()

        persist(AIConfiguration.Kind.LLM, data.get("ai_provider"), data.get("ai_model"), data.get("ai_base_url"),
                settings_row.ai_api_key, clear_key=data.get("clear_api_key", False))
        reader_provider = data.get("reader_provider") or data.get("ai_provider")
        reader_key = settings_row.reader_api_key or (
            settings_row.ai_api_key if reader_provider == data.get("ai_provider") else ""
        )
        persist(AIConfiguration.Kind.DOCUMENT, reader_provider, data.get("reader_model"),
                data.get("reader_base_url") or (data.get("ai_base_url") if reader_provider == data.get("ai_provider") else ""),
                reader_key, data.get("reader_kind"), clear_key=data.get("clear_reader_key", False))

    @staticmethod
    def assign_default(kind):
        replacement = AIConfiguration.objects.filter(kind=kind).first()
        if replacement:
            replacement.is_default = True
            replacement.save(update_fields=["is_default"])

    def test(self, request, form):
        from assistant import selftest

        if not form.is_valid():
            if request.htmx:
                return render(request, "web/manage/_ai_test.html", {"invalid": True})
            return render(request, self.template_name, self.context(form, request=request))
        # Alte 0.17.x-HTMX-Aufrufer erhalten weiterhin ihren bisherigen Einzelschritt.
        legacy_step = request.POST.get("step")
        if request.htmx and legacy_step in selftest.STEPS:
            result = selftest.run_step(legacy_step, form.candidate())
            following = selftest.STEPS[selftest.STEPS.index(legacy_step) + 1:]
            next_step = None if legacy_step == "connection" and result.status == selftest.FAILED else (
                following[0] if following else None
            )
            return render(request, "web/manage/_ai_test.html", {
                "results": [result], "next_step": next_step,
                "next_label": selftest.step_label(next_step) if next_step else "",
                "done": next_step is None,
            })
        candidate = form.candidate()
        job = selftest.start_job(request.user, candidate)
        if request.htmx:
            return render(request, "web/manage/_ai_test.html", {
                "test_job": job, "test_job_results": [],
            })
        return redirect(f"{reverse('manage_ai')}?test_job={job.pk}")


# --- E-Mail und Single Sign-on (nur Superuser, 0.4.0) ---------------------------

class EmailSettingsView(ManageMixin, View):
    """
    SMTP-Server, Absender, Adresse der App und Uhrzeit der Erinnerungen.
    Gespeichert wird in web.SiteSettings; leere Felder gelten als "Wert aus
    der .env" (web.site_config). "Testen" schickt mit den eingegebenen,
    nicht gespeicherten Werten eine E-Mail an die eigene Adresse.
    """
    superuser_only = True
    template_name = "web/manage/email.html"

    def form(self, data=None):
        return EmailSettingsForm(data, instance=SiteSettings.load())

    def context(self, form, test_result=None):
        return {
            "form": form,
            "current": site_config.mail(),
            "reminder_time": site_config.reminder_time(),
            "test_result": test_result,
        }

    def get(self, request):
        return render(request, self.template_name, self.context(self.form()))

    def post(self, request):
        form = self.form(request.POST)
        if not form.is_valid():
            return render(request, self.template_name, self.context(form))
        if request.POST.get("action") == "test":
            return render(request, self.template_name, self.context(form, self.test(request, form.candidate())))
        form.save()
        # Geänderte Uhrzeit in den Zeitplan des Workers übernehmen
        ensure_reminder_schedule()
        messages.success(request, _("The settings have been saved."))
        return redirect("manage_email")

    def test(self, request, candidate):
        """Ergebnis als (Erfolg, Text); nichts wird gespeichert."""
        if not candidate.smtp:
            return False, _("No SMTP server is set.")
        if not request.user.email:
            return False, _("Please enter your email address under Settings first.")
        try:
            build_mail(
                "test", {"user": request.user}, [request.user.email], user_language(request.user),
                config=candidate, connection=smtp_backend(candidate),
            ).send()
        except Exception as error:
            logger.warning("Test der E-Mail-Einstellungen fehlgeschlagen: %s", error)
            return False, _("The test email could not be sent: %(error)s") % {"error": error}
        return True, _("A test email has been sent to %(email)s. Nothing was saved.") % {"email": request.user.email}


class SSOSettingsView(ManageMixin, View):
    """
    Single Sign-on (OpenID Connect): ein/aus, Server, Client und Endpunkte.
    Gespeichert wird in web.SiteSettings; leere Felder gelten als "Wert aus
    der .env" (web.site_config). "Testen" prüft die eingegebenen Werte, ohne
    sie zu speichern (web.sso_check).
    """
    superuser_only = True
    template_name = "web/manage/sso.html"

    def form(self, data=None):
        return SSOSettingsForm(data, instance=SiteSettings.load())

    def context(self, request, form, results=None):
        return {
            "form": form,
            "current": site_config.sso(),
            "results": results,
            # Diese Adresse muss beim SSO-Anbieter als Redirect URI eingetragen sein
            "redirect_uri": request.build_absolute_uri(reverse("oidc_authentication_callback")),
            "endpoint_fields": [form[f"sso_{name}"] for name in SSOSettingsForm.ENDPOINTS],
        }

    def get(self, request):
        return render(request, self.template_name, self.context(request, self.form()))

    def post(self, request):
        from . import sso_check

        form = self.form(request.POST)
        if request.POST.get("action") == "test":
            # Der Test braucht keine vollständigen Angaben: Er nennt, was fehlt
            form.full_clean()
            field_errors = [name for name in form.errors if name != "__all__"]
            if field_errors:
                return render(request, self.template_name, self.context(request, form))
            results = sso_check.run(form.candidate(form.cleaned_data))
            return render(request, self.template_name, self.context(request, form, results))
        if not form.is_valid():
            return render(request, self.template_name, self.context(request, form))
        form.save()
        messages.success(request, _("The settings have been saved."))
        return redirect("manage_sso")


# --- Paperless (nur Superuser, 0.9.0) ------------------------------------------

class PaperlessSettingsView(ManageMixin, View):
    """
    Paperless-ngx: Betriebsart (aus, Links, API), Adresse, Token und Tags.
    "Testen" prüft Adresse und Token mit den eingegebenen, nicht
    gespeicherten Werten; es wird nichts angelegt.
    """
    superuser_only = True
    template_name = "web/manage/paperless.html"

    def form(self, data=None):
        return PaperlessSettingsForm(data, instance=SiteSettings.load())

    def context(self, form, results=None):
        from contracts import paperless

        return {"form": form, "current": paperless.config(), "results": results}

    def get(self, request):
        return render(request, self.template_name, self.context(self.form()))

    def post(self, request):
        from contracts import paperless

        form = self.form(request.POST)
        if request.POST.get("action") == "test":
            form.full_clean()
            if any(name in form.errors for name in ("paperless_url", "token", "paperless_tags")):
                return render(request, self.template_name, self.context(form))
            return render(request, self.template_name, self.context(form, paperless.check(form.candidate())))
        if not form.is_valid():
            return render(request, self.template_name, self.context(form))
        form.save()
        messages.success(request, _("The settings have been saved."))
        return redirect("manage_paperless")


# --- Backup und Import (nur Superuser, 0.9 beta) ------------------------------

# Modelle, deren Anzahl die Bestätigungsseite nennt
BACKUP_SUMMARY_MODELS = (
    "auth.user", "auth.group", "contracts.contract", "contracts.costentry", "contracts.document",
    "contracts.provider", "contracts.category", "contracts.consumer", "contracts.reminder",
    "assistant.conversation",
)


def backup_summary(info):
    """Inhalt eines Backups für die Anzeige: Zeitpunkt und Anzahl je Modell."""
    try:
        created_at = datetime.fromisoformat(info.created_at)
    except ValueError:
        created_at = None
    models = {model._meta.label_lower: model for model in backup.backup_models()}
    return {
        "created_at": created_at,
        "rows": [
            (capfirst(models[label]._meta.verbose_name_plural), info.counts.get(label, 0))
            for label in BACKUP_SUMMARY_MODELS
        ],
    }


class BackupView(ManageMixin, View):
    """
    Seite "Backup": Backup herunterladen und Backup hochladen. Ein Upload wird
    nur geprüft und abgelegt; ersetzt wird erst nach der Bestätigung
    (BackupImportView).
    """
    superuser_only = True
    template_name = "web/manage/backup.html"

    def get(self, request):
        return render(request, self.template_name, {"form": BackupUploadForm()})

    def post(self, request):
        form = BackupUploadForm(request.POST, request.FILES)
        if form.is_valid():
            token = backup.store_upload(form.cleaned_data["file"])
            try:
                info = backup.inspect_backup(backup.upload_path(token))
            except backup.BackupError as error:
                backup.discard_upload(token)
                form.add_error("file", str(error))
            else:
                return render(request, "web/manage/backup_confirm.html", {
                    "token": token,
                    "info": info,
                    "summary": backup_summary(info),
                    "no_users": not info.counts.get("auth.user"),
                    "smtp": site_config.mail().smtp,
                    "installed_version": settings.APP_VERSION,
                })
        return render(request, self.template_name, {"form": form})


class BackupDownloadView(ManageMixin, View):
    """Erstellt ein Backup und liefert es als Download (ohne Passwörter)."""
    superuser_only = True
    http_method_names = ["post"]

    def post(self, request):
        # Zwischendatei statt Arbeitsspeicher: Dokumente können groß sein
        buffer = tempfile.TemporaryFile()
        info = backup.write_backup(buffer)
        buffer.seek(0)
        if info.missing_files:
            logger.warning("Backup ohne fehlende Dateien: %s", ", ".join(info.missing_files))
        logger.info("Backup erstellt von %s", request.user.get_username())
        return FileResponse(
            buffer, as_attachment=True, filename=backup.default_filename(), content_type="application/zip",
        )


class BackupImportView(ManageMixin, View):
    """
    Importiert das zuvor hochgeladene Backup (``token``) oder verwirft es
    (``cancel``). Der Import ersetzt den gesamten Bestand und beendet alle
    Sitzungen, auch die eigene.
    """
    superuser_only = True
    http_method_names = ["post"]

    def post(self, request):
        token = request.POST.get("token", "")
        path = backup.upload_path(token)
        if path is None:
            messages.error(request, _("The uploaded backup is no longer available. Please upload it again."))
            return redirect("manage_backup")
        if "cancel" in request.POST:
            backup.discard_upload(token)
            messages.info(request, _("The import was cancelled. Nothing has been changed."))
            return redirect("manage_backup")
        actor = request.user.get_username()
        try:
            backup.import_backup(path)
        except backup.BackupError as error:
            messages.error(request, str(error))
            return redirect("manage_backup")
        finally:
            backup.discard_upload(token)
        logger.info("Backup importiert von %s", actor)
        # Die eigene Sitzung gibt es nicht mehr
        logout(request)
        messages.success(request, _(
            "The backup has been imported. No user has a password now: "
            "choose a new one via “Forgot password?”."
        ))
        return redirect("login")
