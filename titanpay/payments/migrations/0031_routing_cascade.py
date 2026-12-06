import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("basics", "0029_paymentdetails_bank_name"),
        ("merchant", "0010_agent_frozen_balance"),
        ("payments", "0030_prisma_pay_in_session"),
    ]

    operations = [
        migrations.CreateModel(
            name="RoutingCascade",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False, unique=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "merchant",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="routing_cascades",
                        to="merchant.merchant",
                    ),
                ),
                (
                    "payment_system",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="routing_cascades",
                        to="basics.paymentsystem",
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="RoutingCascadeSlot",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False, unique=True)),
                ("position", models.PositiveIntegerField()),
                (
                    "cascade",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="slots",
                        to="payments.routingcascade",
                    ),
                ),
                (
                    "team",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="cascade_slots",
                        to="basics.traderteam",
                    ),
                ),
                (
                    "trader",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="cascade_slots",
                        to="basics.trader",
                    ),
                ),
            ],
            options={"ordering": ["position"]},
        ),
        migrations.AddConstraint(
            model_name="routingcascade",
            constraint=models.UniqueConstraint(
                condition=models.Q(("merchant__isnull", True)),
                fields=("payment_system",),
                name="uniq_routing_cascade_default_ps",
            ),
        ),
        migrations.AddConstraint(
            model_name="routingcascade",
            constraint=models.UniqueConstraint(
                condition=models.Q(("merchant__isnull", False)),
                fields=("payment_system", "merchant"),
                name="uniq_routing_cascade_merchant_ps",
            ),
        ),
        migrations.AddConstraint(
            model_name="routingcascadeslot",
            constraint=models.UniqueConstraint(
                condition=models.Q(("trader__isnull", False)),
                fields=("cascade", "trader"),
                name="uniq_routing_cascade_slot_trader",
            ),
        ),
        migrations.AddConstraint(
            model_name="routingcascadeslot",
            constraint=models.UniqueConstraint(
                condition=models.Q(("team__isnull", False)),
                fields=("cascade", "team"),
                name="uniq_routing_cascade_slot_team",
            ),
        ),
        migrations.AddConstraint(
            model_name="routingcascadeslot",
            constraint=models.UniqueConstraint(fields=("cascade", "position"), name="uniq_routing_cascade_slot_position"),
        ),
        migrations.AddConstraint(
            model_name="routingcascadeslot",
            constraint=models.CheckConstraint(
                condition=models.Q(trader__isnull=False, team__isnull=True) | models.Q(trader__isnull=True, team__isnull=False),
                name="routing_cascade_slot_trader_xor_team",
            ),
        ),
    ]
