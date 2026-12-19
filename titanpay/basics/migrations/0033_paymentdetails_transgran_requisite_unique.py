from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("basics", "0032_paymentdetails_transgran"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="paymentdetails",
            name="unique_active_phone",
        ),
        migrations.RemoveConstraint(
            model_name="paymentdetails",
            name="unique_active_card_number",
        ),
        migrations.AddConstraint(
            model_name="paymentdetails",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", 1), ("transgran", False)),
                fields=("phone",),
                name="unique_active_phone",
            ),
        ),
        migrations.AddConstraint(
            model_name="paymentdetails",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", 1), ("transgran", False)),
                fields=("card_number",),
                name="unique_active_card_number",
            ),
        ),
        migrations.AddConstraint(
            model_name="paymentdetails",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", 1), ("transgran", True)),
                fields=("group", "phone"),
                name="unique_active_transgran_phone_per_group",
            ),
        ),
        migrations.AddConstraint(
            model_name="paymentdetails",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", 1), ("transgran", True)),
                fields=("group", "card_number"),
                name="unique_active_transgran_card_per_group",
            ),
        ),
    ]
