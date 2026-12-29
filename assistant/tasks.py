"""
Aufgaben für den Worker (django-q2): Antworten des KI-Assistenten laufen
im Hintergrund, damit lange Anfragen den Webserver nicht blockieren.
"""

from django_q.tasks import async_task

from .models import Conversation


def answer_conversation(conversation_id):
    from .agent import answer

    conversation = Conversation.objects.select_related("user").filter(pk=conversation_id).first()
    if conversation is not None and conversation.is_running:
        answer(conversation)


def queue_answer(conversation):
    async_task("assistant.tasks.answer_conversation", conversation.pk, group="assistant")


def queue_inbox_analysis(document_id, run_id):
    """Reiht genau einen bestätigten Inbox-Analyseversuch ein."""
    async_task("assistant.tasks.analyze_inbox_document", document_id, run_id, group="assistant-inbox")


def analyze_inbox_document(document_id, run_id):
    from .inbox_analysis import analyze_inbox_document as analyze

    return analyze(document_id, run_id)


def run_ai_test_step(job_id):
    """Führt genau einen Prüfschritt der KI-Verwaltung im Worker aus."""
    from .selftest import run_job_step

    return run_job_step(job_id)
