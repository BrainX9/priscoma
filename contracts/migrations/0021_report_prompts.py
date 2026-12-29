from django.db import migrations, models
import django.core.validators


class Migration(migrations.Migration):

    dependencies = [
        ("contracts", "0020_contractreportsubscription_weeklycontractreport"),
    ]

    operations = [
        migrations.AddField(
            model_name="contractreportsubscription",
            name="summary_prompt",
            field=models.TextField(
                blank=True,
                help_text="Personal instructions for the AI summary. Leave empty to use the default.",
                validators=[django.core.validators.MaxLengthValidator(4000)],
                verbose_name="AI report prompt",
            ),
        ),
        migrations.AddField(
            model_name="weeklycontractreport",
            name="summary_prompt",
            field=models.TextField(blank=True),
        ),
    ]
