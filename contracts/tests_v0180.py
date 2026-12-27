"""Regressionstests für persönliche und wöchentliche Vertragsberichte (0.18.0)."""

from datetime import date
from unittest.mock import patch
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import translation
from django.utils import timezone
from django.urls import reverse

from . import permissions as perms, reports
from .models import Category, Contract, ContractReportSubscription, Consumer, Provider, WeeklyContractReport
from .report_forms import ContractReportSubscriptionForm
from .report_jobs import create_manual_report, run_scheduled_reports, send_report_email


class ContractReportTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("report-user", email="report@example.test")
        self.other = User.objects.create_user("other-user")
        self.provider = Provider.objects.create(owner=self.user, name="Example provider")
        self.category = Category.objects.create(owner=self.user, name="Utilities")
        self.consumer = Consumer.objects.create(owner=self.user, name="Home")

    def contract(self, owner=None, **kwargs):
        return Contract.objects.create(
            owner=owner or self.user, name=kwargs.pop("name", "Electricity"),
            provider=kwargs.pop("provider", self.provider), category=kwargs.pop("category", self.category),
            consumer=kwargs.pop("consumer", self.consumer), start_date=kwargs.pop("start_date", None), **kwargs,
        )

    def test_report_contains_only_visible_contracts_and_missing_fields(self):
        visible = self.contract()
        hidden_provider = Provider.objects.create(owner=self.other, name="Private provider")
        private = self.contract(owner=self.other, name="Private contract", provider=hidden_provider)
        data, ids = reports.build_report_data(self.user, 30, today=date(2026, 12, 26))
        self.assertEqual(ids, [visible.pk])
        self.assertEqual(data["contract_count"], 1)
        with translation.override("en"):
            data, _ids = reports.build_report_data(self.user, 30, today=date(2026, 12, 26))
            self.assertEqual(data["missing_information"][0]["missing"], [
                "Contract number", "Start date", "Contract term", "Notice period", "Current cost information",
            ])
            self.assertNotIn(private.name, str(data))

    def test_form_requires_email_for_subscription_and_bounds_lookahead(self):
        user = User.objects.create_user("no-email")
        subscription = ContractReportSubscription.objects.create(user=user)
        form = ContractReportSubscriptionForm({"enabled": "on", "lookahead_days": 30, "weekday": 0}, instance=subscription)
        self.assertFalse(form.is_valid())
        self.assertIn("enabled", form.errors)
        valid = ContractReportSubscriptionForm({"lookahead_days": 400, "weekday": 0}, instance=subscription)
        self.assertFalse(valid.is_valid())

    def test_manual_report_is_user_scoped_and_duplicate_running_job_reused(self):
        subscription = ContractReportSubscription.objects.create(user=self.user)
        with patch("contracts.report_jobs.queue_report"):
            first, created = create_manual_report(self.user, subscription)
            second, created_again = create_manual_report(self.user, subscription)
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(WeeklyContractReport.objects.filter(user=self.user).count(), 1)

    @patch("contracts.report_jobs.queue_report")
    def test_create_report_post_accepts_authenticated_request_user(self, queue):
        self.client.force_login(self.user)
        response = self.client.post(reverse("report_list"), {"action": "create_report"})
        report = WeeklyContractReport.objects.get(user=self.user)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("report_detail", kwargs={"pk": report.pk}))
        queue.assert_called_once_with(report)

    @patch("contracts.report_jobs.queue_report")
    def test_scheduled_reports_are_idempotent_per_user_and_week(self, queue):
        today = timezone.localdate()
        subscription = ContractReportSubscription.objects.create(
            user=self.user, enabled=True, weekday=today.weekday(),
        )
        first = run_scheduled_reports()
        second = run_scheduled_reports()
        self.assertEqual(first["queued"], 1)
        self.assertEqual(second["queued"], 0)
        self.assertEqual(queue.call_count, 1)
        self.assertEqual(WeeklyContractReport.objects.filter(user=self.user, scheduled=True).count(), 1)

    def test_report_details_hide_revoked_contract_access(self):
        provider = Provider.objects.create(owner=self.other, name="Private provider")
        category = Category.objects.create(owner=self.other, name="Private category")
        consumer = Consumer.objects.create(owner=self.other, name="Private consumer")
        contract = self.contract(owner=self.other, provider=provider, category=category, consumer=consumer)
        perms.grant_role(contract, self.user, perms.READER)
        report = WeeklyContractReport.objects.create(
            user=self.user, period_start=date(2026, 12, 14), period_end=date(2026, 12, 20),
            status=WeeklyContractReport.Status.DONE, source_contract_ids=[contract.pk],
            data={"contract_count": 1, "cancellation_deadlines": [{
                "contract_id": contract.pk, "contract_name": contract.name,
                "provider_id": provider.pk, "category_id": category.pk,
                "provider": provider.name, "category": category.name,
            }], "missing_information": []},
        )
        perms.revoke_roles(contract, self.user)
        safe, changed = reports.safe_report_data(report)
        self.assertTrue(changed)
        self.assertEqual(safe["cancellation_deadlines"], [])

    def test_cancellation_deadline_uses_notice_date_and_inclusive_window(self):
        contract = self.contract(
            start_date=date(2026, 2, 1), term_value=1, term_unit="years",
            notice_value=1, notice_unit="months",
        )
        data, _ids = reports.build_report_data(self.user, 30, today=date(2026, 12, 1))
        term = contract.current_term(date(2026, 12, 1))
        self.assertEqual(term.notice_by, date(2026, 12, 31))
        self.assertEqual(data["cancellation_deadlines"][0]["notice_by"], "2026-12-31")
        self.assertEqual(data["cancellation_deadlines"][0]["days_left"], 30)

    def test_missing_selected_ai_profile_keeps_structured_report_available(self):
        report = WeeklyContractReport(
            user=self.user, period_start=date(2026, 12, 14), period_end=date(2026, 12, 20),
            profile_was_selected=True, profile_name="Removed profile",
        )
        with translation.override("en"):
            summary, error = reports.generate_summary(report, {"contract_count": 0})
        self.assertEqual(summary, "")
        self.assertIn("structured report is still available", error)

    def test_report_pages_are_private_to_the_owner(self):
        report = WeeklyContractReport.objects.create(
            user=self.user, period_start=date(2026, 12, 14), period_end=date(2026, 12, 20),
        )
        self.client.force_login(self.other)
        response = self.client.get(reverse("report_detail", kwargs={"pk": report.pk}))
        self.assertEqual(response.status_code, 404)

    @override_settings(APP_BASE_URL="https://priscoma.example.test")
    def test_weekly_email_uses_current_subscription_and_private_report_url(self):
        from django.core import mail

        mail.outbox.clear()
        ContractReportSubscription.objects.create(user=self.user, enabled=True)
        report = WeeklyContractReport.objects.create(
            user=self.user, period_start=date(2026, 12, 14), period_end=date(2026, 12, 20),
            status=WeeklyContractReport.Status.DONE,
            email_status=WeeklyContractReport.EmailStatus.PENDING,
            data={"contract_count": 0, "cancellation_deadlines": [], "missing_information": []},
        )
        self.assertEqual(send_report_email(report.pk), "sent")
        report.refresh_from_db()
        self.assertEqual(report.email_status, WeeklyContractReport.EmailStatus.SENT)
        self.assertEqual(report.email_attempts, 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertIn(f"/reports/{report.pk}/", mail.outbox[0].body)
