from django.db import migrations, models


def apply_page_settings(apps, schema_editor):
    # Таблица/тип могли остаться после оборванного migrate: CREATE TABLE
    # падает с pg_type_typname_nsp_index, колонки мерчанта при этом уже есть.
    schema_editor.execute(
        """
        DO $$
        BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = current_schema()
              AND table_name = 'merchant_platformconfig'
          ) THEN
            IF EXISTS (
              SELECT 1 FROM pg_type t
              JOIN pg_namespace n ON n.oid = t.typnamespace
              WHERE t.typname = 'merchant_platformconfig'
                AND n.nspname = current_schema()
            ) THEN
              DROP TYPE merchant_platformconfig CASCADE;
            END IF;
            CREATE TABLE merchant_platformconfig (
              id smallint NOT NULL PRIMARY KEY,
              payment_page_design varchar(32) NOT NULL DEFAULT 'auto'
            );
          END IF;
        END $$;
        """
    )
    schema_editor.execute(
        "ALTER TABLE merchant_merchant "
        "ADD COLUMN IF NOT EXISTS deferred_invoice boolean NOT NULL DEFAULT false"
    )
    schema_editor.execute(
        "ALTER TABLE merchant_merchant "
        "ADD COLUMN IF NOT EXISTS payment_page_design varchar(32) NOT NULL DEFAULT ''"
    )


class Migration(migrations.Migration):

    dependencies = [
        ("merchant", "0011_merchantsolution_xe_markup"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name="PlatformConfig",
                    fields=[
                        (
                            "id",
                            models.PositiveSmallIntegerField(
                                default=1, editable=False, primary_key=True, serialize=False
                            ),
                        ),
                        ("payment_page_design", models.CharField(default="auto", max_length=32)),
                    ],
                ),
                migrations.AddField(
                    model_name="merchant",
                    name="deferred_invoice",
                    field=models.BooleanField(default=False),
                ),
                migrations.AddField(
                    model_name="merchant",
                    name="payment_page_design",
                    field=models.CharField(blank=True, default="", max_length=32),
                ),
            ],
            database_operations=[
                migrations.RunPython(apply_page_settings, migrations.RunPython.noop),
            ],
        ),
    ]
