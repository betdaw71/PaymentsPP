from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0036_express_provider"),
    ]

    operations = [
        migrations.AddField(
            model_name="expressmethod",
            name="cross_border_currency",
            field=models.CharField(blank=True, default="", max_length=8),
        ),
    ]
