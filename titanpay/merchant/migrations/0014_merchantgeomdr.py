from django.db import migrations, models
import django.core.validators
import django.db.models.deletion
import uuid


class Migration(migrations.Migration):

    dependencies = [
        ("basics", "0034_paymentdetailsgroup_transgran"),
        ("merchant", "0013_merchantsolution_payment_page_design"),
    ]

    operations = [
        migrations.CreateModel(
            name="MerchantGeoMdr",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                        unique=True,
                    ),
                ),
                (
                    "cross_border_currency",
                    models.CharField(max_length=8),
                ),
                (
                    "mdr_in",
                    models.DecimalField(
                        decimal_places=2,
                        default=0,
                        max_digits=32,
                        validators=[
                            django.core.validators.MinValueValidator(0),
                            django.core.validators.MaxValueValidator(100),
                        ],
                    ),
                ),
                (
                    "merchant",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="geo_mdr",
                        to="merchant.merchant",
                    ),
                ),
                (
                    "payment_system",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="basics.paymentsystem",
                    ),
                ),
            ],
        ),
        migrations.AddConstraint(
            model_name="merchantgeomdr",
            constraint=models.UniqueConstraint(
                fields=("merchant", "payment_system", "cross_border_currency"),
                name="uniq_merchant_geo_mdr",
            ),
        ),
    ]
