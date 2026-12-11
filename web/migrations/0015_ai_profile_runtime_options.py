import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("web", "0014_chatgpt_ext_agent_host_id_urn")]
    operations = [
        migrations.AddField(
            model_name="aiconfiguration", name="timeout_seconds",
            field=models.PositiveSmallIntegerField(blank=True, null=True, validators=[django.core.validators.MaxValueValidator(280)], verbose_name="request timeout (seconds)"),
        ),
        migrations.AddField(
            model_name="aiconfiguration", name="thinking_off",
            field=models.BooleanField(default=False, verbose_name="disable thinking"),
        ),
        migrations.AddConstraint(
            model_name="aiconfiguration",
            constraint=models.CheckConstraint(condition=models.Q(timeout_seconds__isnull=True) | models.Q(timeout_seconds__lte=280), name="ai_profile_timeout_at_most_280"),
        ),
    ]
