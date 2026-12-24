from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("basics", "0031_exchangebotsettings"),
    ]

    operations = [
        migrations.AddField(
            model_name="paymentdetails",
            name="transgran",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="paymentdetails",
            name="transgran_geo",
            field=models.CharField(blank=True, default="", max_length=8),
        ),
    ]
