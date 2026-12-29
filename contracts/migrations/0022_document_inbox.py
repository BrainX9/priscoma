import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
import contracts.documents


class Migration(migrations.Migration):

    dependencies = [
        ("contracts", "0021_report_prompts"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="InboxDocument",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("file", models.FileField(blank=True, max_length=255, upload_to=contracts.documents.inbox_upload_to, validators=[contracts.documents.validate_inbox_file], verbose_name="file")),
                ("original_name", models.CharField(max_length=255, verbose_name="file name")),
                ("sha256", models.CharField(db_index=True, max_length=64)),
                ("status", models.CharField(choices=[("new", "new"), ("analyzing", "analysis running"), ("analyzed", "analysis complete"), ("assigned", "assigned"), ("error", "error")], default="new", max_length=20, verbose_name="status")),
                ("analysis_error", models.CharField(blank=True, max_length=80)),
                ("analysis_run_id", models.UUIDField(blank=True, editable=False, null=True)),
                ("analysis_claimed", models.BooleanField(default=False, editable=False)),
                ("analysis_started_at", models.DateTimeField(blank=True, null=True)),
                ("analyzed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="created at")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="updated at")),
                ("document", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="inbox_item", to="contracts.document", verbose_name="contract document")),
                ("owner", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="inbox_documents", to=settings.AUTH_USER_MODEL, verbose_name="owner")),
            ],
            options={
                "verbose_name": "inbox document",
                "verbose_name_plural": "inbox documents",
                "ordering": ["-created_at", "-id"],
                "indexes": [models.Index(fields=["owner", "status", "created_at"], name="inbox_owner_status_idx")],
                "constraints": [models.CheckConstraint(condition=models.Q(models.Q(("document__isnull", False), ("file", ""), ("status", "assigned")), models.Q(models.Q(("status", "assigned"), _negated=True), ("document__isnull", True), models.Q(("file", ""), _negated=True)), _connector="OR"), name="inbox_assigned_matches_document")],
            },
        ),
        migrations.CreateModel(
            name="InboxSuggestion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(choices=[("match", "possible contract match"), ("contract_field", "contract change"), ("create_contract", "new contract")], max_length=24, verbose_name="type")),
                ("field_name", models.CharField(blank=True, max_length=40)),
                ("previous_value", models.TextField(blank=True)),
                ("proposed_value", models.TextField(blank=True)),
                ("valid_from", models.DateField(blank=True, null=True)),
                ("evidence", models.TextField(blank=True)),
                ("confidence", models.DecimalField(blank=True, decimal_places=3, max_digits=4, null=True, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(1)])),
                ("data", models.JSONField(blank=True, default=dict)),
                ("status", models.CharField(choices=[("pending", "waiting for approval"), ("accepted", "accepted"), ("rejected", "rejected"), ("failed", "failed")], default="pending", max_length=20, verbose_name="status")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="created at")),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
                ("contract", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="inbox_suggestions", to="contracts.contract", verbose_name="contract")),
                ("inbox_document", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="suggestions", to="contracts.inboxdocument", verbose_name="inbox document")),
            ],
            options={
                "verbose_name": "inbox suggestion",
                "verbose_name_plural": "inbox suggestions",
                "ordering": ["created_at", "id"],
                "indexes": [models.Index(fields=["inbox_document", "status"], name="inbox_suggestion_status_idx")],
            },
        ),
    ]
