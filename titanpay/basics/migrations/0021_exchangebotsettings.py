from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("basics", "0020_alter_paymentdetailsgroup_auto_live"),
    ]

    operations = [
        migrations.CreateModel(
            name="ExchangeBotSettings",
            fields=[
                ("id", models.PositiveSmallIntegerField(default=1, primary_key=True, serialize=False)),
                ("config", models.JSONField(blank=True, default=dict)),
                ("secrets", models.TextField(blank=True, default="")),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "Exchange bot",
            },
        ),
    ]
