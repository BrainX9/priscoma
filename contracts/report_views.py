"""Persönliche Vertragsberichte; alle Abfragen sind benutzergebunden."""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views import View

from . import report_jobs
from .models import ContractReportSubscription, WeeklyContractReport
from .report_forms import ContractReportSubscriptionForm


class ContractReportsView(LoginRequiredMixin, View):
    template_name = "web/reports/list.html"

    def subscription(self, user):
        subscription, _created = ContractReportSubscription.objects.get_or_create(user=user)
        return subscription

    @staticmethod
    def report_rows(user):
        rows = []
        for report in WeeklyContractReport.objects.filter(user=user)[:20]:
            rows.append({"report": report, **report_jobs.display_data(report)})
        return rows

    def render_page(self, request, form=None):
        subscription = self.subscription(request.user)
        return render(request, self.template_name, {
            "form": form or ContractReportSubscriptionForm(instance=subscription),
            "reports": self.report_rows(request.user),
        })

    def get(self, request):
        return self.render_page(request)

    def post(self, request):
        subscription = self.subscription(request.user)
        action = request.POST.get("action")
        if action == "save_subscription":
            form = ContractReportSubscriptionForm(request.POST, instance=subscription)
            if not form.is_valid():
                return self.render_page(request, form)
            form.save()
            messages.success(request, _("Report settings saved."))
            return redirect("report_list")
        if action == "reset_prompt":
            subscription.summary_prompt = ""
            subscription.save(update_fields=["summary_prompt", "updated_at"])
            messages.success(request, _("The AI report prompt has been reset to the default."))
            return redirect("report_list")
        if action == "create_report":
            report, created = report_jobs.create_manual_report(request.user, subscription)
            if created:
                messages.success(request, _("The report is being prepared."))
            else:
                messages.info(request, _("A report is already being prepared."))
            return redirect("report_detail", pk=report.pk)
        raise Http404


class ContractReportDetailView(LoginRequiredMixin, View):
    template_name = "web/reports/detail.html"

    def get(self, request, pk):
        report = get_object_or_404(WeeklyContractReport, pk=pk, user=request.user)
        display = report_jobs.display_data(report)
        for key in ("cancellation_deadlines", "missing_information"):
            for row in display["data"].get(key, []):
                row["url"] = reverse("contract_detail", kwargs={"pk": row["contract_id"]})
        return render(request, self.template_name, {
            "report": report,
            **display,
            "cancellation_deadlines": display["data"].get("cancellation_deadlines", []),
            "missing_information": display["data"].get("missing_information", []),
        })
