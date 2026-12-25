import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("merchant", "0001_initial"),
        ("payments", "0035_fynzah_pay_in_session"),
    ]

    operations = [
        migrations.CreateModel(
            name="ExpressIntegrationConfig",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False, unique=True)),
                ("bearer_token", models.CharField(db_index=True, max_length=128, unique=True)),
                ("webhook_secret", models.CharField(max_length=128)),
                ("active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("merchant", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="express_integration", to="merchant.merchant")),
            ],
        ),
        migrations.CreateModel(
            name="ExpressMethod",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False, unique=True)),
                ("code", models.CharField(max_length=64)),
                ("currency", models.CharField(max_length=8)),
                ("min_amount", models.DecimalField(decimal_places=2, max_digits=18)),
                ("max_amount", models.DecimalField(decimal_places=2, max_digits=18)),
                ("total_fee", models.DecimalField(decimal_places=2, max_digits=8)),
                ("usdt_rate", models.DecimalField(decimal_places=6, default=100, max_digits=18)),
                ("receipt_required", models.BooleanField(default=False)),
                ("kind", models.CharField(choices=[("card", "Card"), ("sbp", "SBP"), ("transgran_sbp", "Cross-border SBP")], default="card", max_length=32)),
                ("payment_system_name", models.CharField(blank=True, default="", max_length=64)),
                ("active", models.BooleanField(default=True)),
                ("config", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="methods", to="payments.expressintegrationconfig")),
            ],
        ),
        migrations.AddConstraint(
            model_name="expressmethod",
            constraint=models.UniqueConstraint(fields=("config", "code"), name="express_method_code_per_config"),
        ),
        migrations.CreateModel(
            name="ExpressOrder",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False, unique=True)),
                ("external_id", models.CharField(db_index=True, max_length=32, unique=True)),
                ("needed_amount", models.DecimalField(decimal_places=2, max_digits=18)),
                ("payment_amount", models.DecimalField(decimal_places=2, max_digits=18)),
                ("paid_amount", models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
                ("net_usdt", models.DecimalField(blank=True, decimal_places=6, max_digits=18, null=True)),
                ("status", models.CharField(default="payment_wait", max_length=32)),
                ("webhook_url", models.URLField(max_length=500)),
                ("user_uid", models.CharField(blank=True, default="", max_length=64)),
                ("user_orders", models.IntegerField(default=0)),
                ("is_test", models.BooleanField(default=False)),
                ("credentials", models.CharField(max_length=255)),
                ("bank_name", models.CharField(blank=True, default="", max_length=128)),
                ("recipient_name", models.CharField(blank=True, default="", max_length=128)),
                ("recipient_country", models.CharField(blank=True, default="", max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("config", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="orders", to="payments.expressintegrationconfig")),
                ("method", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="orders", to="payments.expressmethod")),
                ("pay_in", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="express_order", to="payments.payin")),
            ],
        ),
        migrations.CreateModel(
            name="ExpressReceipt",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False, unique=True)),
                ("kind", models.CharField(max_length=32)),
                ("evidence_request_id", models.CharField(blank=True, default="", max_length=64)),
                ("content_type", models.CharField(max_length=64)),
                ("body", models.FileField(upload_to="express-receipts/")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("order", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="receipts", to="payments.expressorder")),
            ],
        ),
        migrations.CreateModel(
            name="ExpressWithdrawal",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False, unique=True)),
                ("client_request_id", models.CharField(max_length=64)),
                ("amount", models.DecimalField(decimal_places=6, max_digits=18)),
                ("wallet", models.CharField(max_length=128)),
                ("status", models.CharField(default="pending", max_length=16)),
                ("txid", models.CharField(blank=True, default="", max_length=128)),
                ("is_test", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("config", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="withdrawals", to="payments.expressintegrationconfig")),
            ],
        ),
        migrations.AddConstraint(
            model_name="expresswithdrawal",
            constraint=models.UniqueConstraint(fields=("config", "client_request_id"), name="express_withdrawal_request_per_config"),
        ),
    ]
