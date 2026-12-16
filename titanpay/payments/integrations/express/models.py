from __future__ import annotations

import uuid

from django.db import models


class ExpressIntegrationConfig(models.Model):
    """Bearer token and SIGN secret for the Express exchanger contract."""

    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    merchant = models.OneToOneField(
        to="merchant.Merchant",
        on_delete=models.CASCADE,
        related_name="express_integration",
    )
    bearer_token = models.CharField(max_length=128, unique=True, db_index=True)
    webhook_secret = models.CharField(max_length=128)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "payments"

    def __str__(self) -> str:
        user = getattr(self.merchant, "user", None)
        return f"Express:{getattr(user, 'username', self.merchant_id)}"


class ExpressMethod(models.Model):
    KIND_CARD = "card"
    KIND_SBP = "sbp"
    KIND_TRANSGRAN = "transgran_sbp"
    KIND_CHOICES = (
        (KIND_CARD, "Card"),
        (KIND_SBP, "SBP"),
        (KIND_TRANSGRAN, "Cross-border SBP"),
    )

    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    config = models.ForeignKey(ExpressIntegrationConfig, on_delete=models.CASCADE, related_name="methods")
    code = models.CharField(max_length=64)
    currency = models.CharField(max_length=8)
    min_amount = models.DecimalField(max_digits=18, decimal_places=2)
    max_amount = models.DecimalField(max_digits=18, decimal_places=2)
    total_fee = models.DecimalField(max_digits=8, decimal_places=2)
    usdt_rate = models.DecimalField(max_digits=18, decimal_places=6, default=100)
    receipt_required = models.BooleanField(default=False)
    kind = models.CharField(max_length=32, choices=KIND_CHOICES, default=KIND_CARD)
    payment_system_name = models.CharField(max_length=64, blank=True, default="")
    # PiPay geo for transgran banks (UZS / TJS / BRL). Empty for local card/SBP.
    cross_border_currency = models.CharField(max_length=8, blank=True, default="")
    active = models.BooleanField(default=True)

    class Meta:
        app_label = "payments"
        constraints = [
            models.UniqueConstraint(fields=["config", "code"], name="express_method_code_per_config"),
        ]


class ExpressOrder(models.Model):
    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    config = models.ForeignKey(ExpressIntegrationConfig, on_delete=models.CASCADE, related_name="orders")
    external_id = models.CharField(max_length=32, unique=True, db_index=True)
    method = models.ForeignKey(ExpressMethod, on_delete=models.PROTECT, related_name="orders")
    needed_amount = models.DecimalField(max_digits=18, decimal_places=2)
    payment_amount = models.DecimalField(max_digits=18, decimal_places=2)
    paid_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    net_usdt = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    status = models.CharField(max_length=32, default="payment_wait")
    webhook_url = models.URLField(max_length=500)
    user_uid = models.CharField(max_length=64, blank=True, default="")
    user_orders = models.IntegerField(default=0)
    is_test = models.BooleanField(default=False)
    credentials = models.CharField(max_length=255)
    bank_name = models.CharField(max_length=128, blank=True, default="")
    recipient_name = models.CharField(max_length=128, blank=True, default="")
    recipient_country = models.CharField(max_length=64, blank=True, default="")
    pay_in = models.OneToOneField(
        to="payments.PayIn",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="express_order",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "payments"


class ExpressReceipt(models.Model):
    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    order = models.ForeignKey(ExpressOrder, on_delete=models.CASCADE, related_name="receipts")
    kind = models.CharField(max_length=32)
    evidence_request_id = models.CharField(max_length=64, blank=True, default="")
    content_type = models.CharField(max_length=64)
    body = models.FileField(upload_to="express-receipts/")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "payments"


class ExpressWithdrawal(models.Model):
    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    config = models.ForeignKey(ExpressIntegrationConfig, on_delete=models.CASCADE, related_name="withdrawals")
    client_request_id = models.CharField(max_length=64)
    amount = models.DecimalField(max_digits=18, decimal_places=6)
    wallet = models.CharField(max_length=128)
    status = models.CharField(max_length=16, default="pending")
    txid = models.CharField(max_length=128, blank=True, default="")
    is_test = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "payments"
        constraints = [
            models.UniqueConstraint(
                fields=["config", "client_request_id"],
                name="express_withdrawal_request_per_config",
            ),
        ]
