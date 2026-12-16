from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0037_expressmethod_cross_border_currency"),
    ]

    operations = [
        migrations.AddField(
            model_name="payin",
            name="deferred",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="payin",
            name="deferred_ftd",
            field=models.BooleanField(blank=True, null=True),
        ),
    ]
