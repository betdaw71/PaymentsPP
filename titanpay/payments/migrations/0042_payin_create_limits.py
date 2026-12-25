from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0041_triada_pay_in_session"),
    ]

    operations = [
        migrations.AddField(
            model_name="payin",
            name="merchant_response_ms",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="PayinCreateLimits",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("provider_timeout_ms", models.PositiveIntegerField(default=1500)),
                ("cascade_budget_ms", models.PositiveIntegerField(default=2000)),
                ("max_cascade_providers", models.PositiveIntegerField(default=2)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
    ]
