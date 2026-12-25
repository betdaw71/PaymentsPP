from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("basics", "0035_paymentdetailsgroup_sender_banks"),
    ]

    operations = [
        migrations.AddField(
            model_name="traderteam",
            name="max_open_per_detail",
            field=models.PositiveSmallIntegerField(default=4),
        ),
    ]
