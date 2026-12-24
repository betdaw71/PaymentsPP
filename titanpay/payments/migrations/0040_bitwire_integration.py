import django.db.models.deletion
import payments.integrations.bitwire.models
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("merchant", "0001_initial"),
        ("payments", "0039_merchant_callback_retry"),
    ]

    operations = [
        migrations.CreateModel(
            name="BitwireIntegrationConfig",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False, unique=True)),
                ("api_key", models.CharField(db_index=True, default=payments.integrations.bitwire.models._token, max_length=128, unique=True)),
                ("secret_key", models.CharField(default=payments.integrations.bitwire.models._token, max_length=128)),
                ("active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("merchant", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="bitwire_integration", to="merchant.merchant")),
            ],
        ),
        migrations.CreateModel(
            name="BitwireAuthToken",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False, unique=True)),
                ("token", models.CharField(db_index=True, max_length=128, unique=True)),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("config", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="tokens", to="payments.bitwireintegrationconfig")),
            ],
        ),
        migrations.CreateModel(
            name="BitwireOrderSession",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False, unique=True)),
                ("internal_id", models.CharField(db_index=True, max_length=64)),
                ("operation_type", models.CharField(blank=True, default="", max_length=32)),
                ("callback_url", models.TextField()),
                ("cancelled_by_provider", models.BooleanField(default=False)),
                ("last_notified_status", models.CharField(blank=True, default="", max_length=16)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("config", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="orders", to="payments.bitwireintegrationconfig")),
                ("pay_in", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="bitwire_session", to="payments.payin")),
                ("pay_out", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="bitwire_session", to="payments.payout")),
            ],
        ),
        migrations.AddConstraint(
            model_name="bitwireordersession",
            constraint=models.UniqueConstraint(fields=("config", "internal_id"), name="bitwire_order_internal_id_per_shop"),
        ),
    ]
