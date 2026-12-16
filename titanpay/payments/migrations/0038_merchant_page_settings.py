from django.db import migrations, models


def apply_deferred_fields(apps, schema_editor):
    schema_editor.execute(
        "ALTER TABLE payments_payin "
        "ADD COLUMN IF NOT EXISTS deferred boolean NOT NULL DEFAULT false"
    )
    schema_editor.execute(
        "ALTER TABLE payments_payin "
        "ADD COLUMN IF NOT EXISTS deferred_ftd boolean NULL"
    )


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0037_expressmethod_cross_border_currency"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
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
            ],
            database_operations=[
                migrations.RunPython(apply_deferred_fields, migrations.RunPython.noop),
            ],
        ),
    ]
