from django.db import migrations, models


def add_xe_markup_if_missing(apps, schema_editor):
    schema_editor.execute(
        "ALTER TABLE basics_traderteamrates "
        "ADD COLUMN IF NOT EXISTS xe_markup numeric(6, 2) NULL"
    )


class Migration(migrations.Migration):

    dependencies = [
        ("basics", "0029_paymentdetails_bank_name"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddField(
                    model_name="traderteamrates",
                    name="xe_markup",
                    field=models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True),
                ),
            ],
            database_operations=[
                migrations.RunPython(add_xe_markup_if_missing, migrations.RunPython.noop),
            ],
        ),
    ]
