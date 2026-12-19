from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("usermanagement", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="supportmember",
            name="is_partner_admin",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="supportmember",
            name="pool_owner",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="pool_supports",
                to="usermanagement.supportmember",
            ),
        ),
    ]
