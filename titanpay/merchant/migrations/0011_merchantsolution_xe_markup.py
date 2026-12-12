from decimal import Decimal

from django.db import migrations, models


def add_xe_markup_if_missing(apps, schema_editor):
    schema_editor.execute(
        "ALTER TABLE merchant_merchantsolution "
        "ADD COLUMN IF NOT EXISTS xe_markup numeric(6, 2) NULL"
    )


def set_aggrepay_xe_plus_4(apps, schema_editor):
    MerchantSolution = apps.get_model("merchant", "MerchantSolution")
    MerchantSolution.objects.filter(
        merchant__user__username__iexact="aggrepay",
        payment_system__currency__symbol__iexact="KZT",
    ).update(xe_markup=Decimal("1.04"))


class Migration(migrations.Migration):

    dependencies = [
        ("merchant", "0010_agent_frozen_balance"),
    ]

    operations = [
        # Колонка уже могла быть создана вручную. Состояние Django всё равно
        # должно знать поле, а ALTER выполняется только если колонки нет.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddField(
                    model_name="merchantsolution",
                    name="xe_markup",
                    field=models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True),
                ),
            ],
            database_operations=[
                migrations.RunPython(add_xe_markup_if_missing, migrations.RunPython.noop),
            ],
        ),
        migrations.RunPython(set_aggrepay_xe_plus_4, migrations.RunPython.noop),
    ]
