from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0032_grx_pay_in_session"),
    ]

    operations = [
        migrations.AddField(
            model_name="melbetintegrationconfig",
            name="report_active",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="melbetintegrationconfig",
            name="report_public_key",
            field=models.CharField(blank=True, db_index=True, default=None, max_length=128, null=True, unique=True),
        ),
        migrations.AddField(
            model_name="melbetintegrationconfig",
            name="report_secret_key",
            field=models.CharField(blank=True, default="", max_length=128),
        ),
        migrations.AddIndex(
            model_name="melbettransactionsession",
            index=models.Index(fields=["config", "created_at"], name="melbet_session_cfg_created"),
        ),
    ]
