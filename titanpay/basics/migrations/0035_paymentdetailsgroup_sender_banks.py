from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("basics", "0034_paymentdetailsgroup_transgran"),
    ]

    operations = [
        migrations.AddField(
            model_name="paymentdetailsgroup",
            name="allowed_sender_banks",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="paymentdetailsgroup",
            name="sender_banks_restricted",
            field=models.BooleanField(default=False),
        ),
    ]
