from django.db import migrations, models


def add_solution_design_if_missing(apps, schema_editor):
    schema_editor.execute(
        "ALTER TABLE merchant_merchantsolution "
        "ADD COLUMN IF NOT EXISTS payment_page_design varchar(32) NOT NULL DEFAULT ''"
    )


class Migration(migrations.Migration):

    dependencies = [
        ("merchant", "0012_merchant_page_settings"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddField(
                    model_name="merchantsolution",
                    name="payment_page_design",
                    field=models.CharField(blank=True, default="", max_length=32),
                ),
            ],
            database_operations=[
                migrations.RunPython(add_solution_design_if_missing, migrations.RunPython.noop),
            ],
        ),
    ]
