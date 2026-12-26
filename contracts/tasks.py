"""
Aufgaben für den Hintergrund-Worker (django-q2, Version 0.5 beta).
Der tägliche Zeitplan wird in ContractsConfig.ready angelegt.
"""

from . import reminders
from . import report_jobs


def send_due_reminders():
    """
    Täglicher Versand der Erinnerungen. Das Ergebnis (nur Zähler) zeigt
    Verwaltung › System übersetzt an.
    """
    return reminders.send_due_reminders().as_dict()


def run_weekly_contract_reports():
    """Täglicher lokaler Zeitplan prüft wöchentliche Berichtsabos."""
    return report_jobs.run_scheduled_reports()


def run_contract_report(report_id):
    """Erstellt einen Bericht im Worker und verschickt bei Bedarf die E-Mail."""
    return report_jobs.run_report(report_id)


def send_contract_report_email(report_id):
    """Versendet beziehungsweise wiederholt den E-Mail-Versand eines Berichts."""
    return report_jobs.send_report_email(report_id)
