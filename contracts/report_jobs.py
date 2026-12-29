"""Worker-Aufgaben für wöchentliche Vertragsberichte und deren E-Mail."""

import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from . import reports
from .mail import absolute_url, build_mail
from .models import ContractReportSubscription, WeeklyContractReport

logger = logging.getLogger(__name__)


def queue_report(report):
    from django_q.tasks import async_task

    async_task("contracts.tasks.run_contract_report", report.pk, group="contract-reports")


def queue_report_email(report):
    from django_q.tasks import async_task

    async_task("contracts.tasks.send_contract_report_email", report.pk, group="contract-reports")


def create_manual_report(user, subscription):
    """Reiht einen privaten Bericht ein; parallele Klicks teilen denselben Job."""
    with transaction.atomic():
        # Sperre auf dem Benutzer verhindert zwei parallele erste Jobs, wenn
        # noch kein Bericht existiert, den select_for_update sperren könnte.
        get_user_model()._default_manager.select_for_update().filter(pk=user.pk).first()
        running = WeeklyContractReport.objects.select_for_update().filter(
            user=user, scheduled=False, status__in=(
                WeeklyContractReport.Status.QUEUED, WeeklyContractReport.Status.RUNNING,
            ),
        ).first()
        if running:
            return running, False
        today = timezone.localdate()
        start, end = reports.previous_week(today)
        report = WeeklyContractReport.objects.create(
            user=user, period_start=start, period_end=end, lookahead_days=subscription.lookahead_days,
            ai_configuration=subscription.ai_configuration,
            profile_was_selected=subscription.profile_was_selected,
            profile_name=subscription.profile_name,
            summary_prompt=subscription.summary_prompt,
        )
    try:
        queue_report(report)
    except Exception as error:
        logger.warning("Vertragsbericht konnte nicht eingereiht werden (%s)", type(error).__name__)
        report.status = WeeklyContractReport.Status.ERROR
        report.error = str(_("The report could not be queued. Check that the worker is running."))
        report.save(update_fields=["status", "error", "updated_at"])
    return report, True


def run_scheduled_reports():
    """Täglicher Worker-Tick: erstellt Berichte am gewählten lokalen Wochentag."""
    today = timezone.localdate()
    start, end = reports.previous_week(today)
    week_key = today - timedelta(days=today.weekday())
    queued = 0
    subscriptions = ContractReportSubscription.objects.select_related("user", "ai_configuration").filter(
        enabled=True, weekday=today.weekday(), user__is_active=True,
    )
    for subscription in subscriptions.iterator():
        report, created = WeeklyContractReport.objects.get_or_create(
            user=subscription.user, scheduled=True, week_key=week_key,
            defaults={
                "period_start": start, "period_end": end,
                "lookahead_days": subscription.lookahead_days,
                "ai_configuration": subscription.ai_configuration,
                "profile_was_selected": subscription.profile_was_selected,
                "profile_name": subscription.profile_name,
                "summary_prompt": subscription.summary_prompt,
                "email_status": WeeklyContractReport.EmailStatus.PENDING,
            },
        )
        if created:
            try:
                queue_report(report)
                queued += 1
            except Exception as error:
                logger.warning("Geplanter Vertragsbericht konnte nicht eingereiht werden (%s)", type(error).__name__)
                report.status = WeeklyContractReport.Status.ERROR
                report.error = str(_("The report could not be queued. Check that the worker is running."))
                report.save(update_fields=["status", "error", "updated_at"])

    retry_before = timezone.now() - timedelta(hours=12)
    retries = WeeklyContractReport.objects.filter(
        scheduled=True, status=WeeklyContractReport.Status.DONE,
        email_status=WeeklyContractReport.EmailStatus.FAILED, email_attempts__lt=3,
        updated_at__lt=retry_before, user__is_active=True,
        user__contract_report_subscription__enabled=True,
    )
    retried = 0
    for report in retries.iterator():
        try:
            queue_report_email(report)
            retried += 1
        except Exception as error:
            logger.warning("Vertragsbericht-E-Mail konnte nicht erneut eingereiht werden (%s)", type(error).__name__)
    return {"queued": queued, "email_retries": retried}


def run_report(report_id):
    with transaction.atomic():
        # Nur den Bericht sperren: ``ai_configuration`` ist optional und
        # select_related erzeugt dafür einen LEFT JOIN. PostgreSQL kann die
        # nullable Seite dieses Joins nicht mit FOR UPDATE sperren.
        report = WeeklyContractReport.objects.select_for_update(of=("self",)).select_related(
            "user", "ai_configuration",
        ).filter(pk=report_id).first()
        if not report or report.status != WeeklyContractReport.Status.QUEUED:
            return "ignored"
        if not report.user.is_active:
            report.status = WeeklyContractReport.Status.ERROR
            report.error = str(_("This account is inactive."))
            report.save(update_fields=["status", "error", "updated_at"])
            return "inactive"
        if report.scheduled and not ContractReportSubscription.objects.filter(
            user=report.user, enabled=True,
        ).exists():
            report.status = WeeklyContractReport.Status.ERROR
            report.email_status = WeeklyContractReport.EmailStatus.NONE
            report.error = str(_("The email subscription was turned off before this report ran."))
            report.save(update_fields=["status", "email_status", "error", "updated_at"])
            return "unsubscribed"
        report.status = WeeklyContractReport.Status.RUNNING
        report.save(update_fields=["status", "updated_at"])

    try:
        reports.prepare_report(report)
    except Exception as error:
        logger.warning("Vertragsbericht konnte nicht erstellt werden (%s)", type(error).__name__)
        report.status = WeeklyContractReport.Status.ERROR
        report.error = str(_("The report could not be created. Try again later."))
        report.save(update_fields=["status", "error", "updated_at"])
        return "error"

    if report.scheduled and report.email_status == WeeklyContractReport.EmailStatus.PENDING:
        send_report_email(report.pk)
    return "done"


def display_data(report):
    data, access_changed = reports.safe_report_data(report)
    return {
        "data": data,
        "summary": "" if access_changed else report.summary,
        "summary_withheld": access_changed and bool(report.summary),
    }


def send_report_email(report_id):
    """Sendet höchstens einmal parallel; Fehler werden kontrolliert retrybar gespeichert."""
    with transaction.atomic():
        report = WeeklyContractReport.objects.select_for_update().select_related("user").filter(pk=report_id).first()
        if not report or report.status != WeeklyContractReport.Status.DONE:
            return "ignored"
        if report.email_status in (WeeklyContractReport.EmailStatus.NONE, WeeklyContractReport.EmailStatus.SENT,
                                   WeeklyContractReport.EmailStatus.SENDING):
            return "ignored"
        subscription = ContractReportSubscription.objects.filter(user=report.user, enabled=True).first()
        if not subscription:
            report.email_status = WeeklyContractReport.EmailStatus.NONE
            report.save(update_fields=["email_status", "updated_at"])
            return "unsubscribed"
        if not report.user.is_active or not report.user.email:
            report.email_status = WeeklyContractReport.EmailStatus.FAILED
            report.email_attempts += 1
            report.email_error = str(_("An active account email address is required."))
            report.save(update_fields=["email_status", "email_attempts", "email_error", "updated_at"])
            return "no_email"
        if report.email_attempts >= 3:
            return "attempt_limit"
        report.email_status = WeeklyContractReport.EmailStatus.SENDING
        report.email_attempts += 1
        report.email_started_at = timezone.now()
        report.email_error = ""
        report.save(update_fields=["email_status", "email_attempts", "email_started_at", "email_error", "updated_at"])

    visible = display_data(report)
    report_url = absolute_url(reverse("report_detail", kwargs={"pk": report.pk}))
    context = {
        "recipient": report.user,
        "report": report,
        "report_url": report_url,
        "cancellation_deadlines": visible["data"].get("cancellation_deadlines", []),
        "missing_information": visible["data"].get("missing_information", []),
        "summary": visible["summary"],
        "summary_withheld": visible["summary_withheld"],
    }
    try:
        build_mail("weekly_contract_report", context, [report.user.email]).send(fail_silently=False)
    except Exception as error:
        logger.warning("Vertragsbericht-E-Mail konnte nicht gesendet werden (%s)", type(error).__name__)
        report.email_status = WeeklyContractReport.EmailStatus.FAILED
        report.email_error = str(_("Email delivery failed. The worker will retry up to two times."))
        report.save(update_fields=["email_status", "email_error", "updated_at"])
        return "failed"

    report.email_status = WeeklyContractReport.EmailStatus.SENT
    report.email_sent_at = timezone.now()
    report.email_error = ""
    report.save(update_fields=["email_status", "email_sent_at", "email_error", "updated_at"])
    return "sent"
