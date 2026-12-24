from __future__ import annotations

import secrets
import uuid

from django.db import models


def _token() -> str:
    return secrets.token_hex(24)


class BitwireIntegrationConfig(models.Model):
    """Shop credentials BitWire stores as login, password, apiKey and secretKey."""

    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    merchant = models.OneToOneField(
        to="merchant.Merchant",
        on_delete=models.CASCADE,
        related_name="bitwire_integration",
    )
    api_key = models.CharField(max_length=128, unique=True, db_index=True, default=_token)
    secret_key = models.CharField(max_length=128, default=_token)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "payments"

    def __str__(self) -> str:
        user = getattr(self.merchant, "user", None)
        return f"BitWire:{getattr(user, 'username', self.merchant_id)}"


class BitwireAuthToken(models.Model):
    """Bearer token issued by POST /api/auth/sign-in."""

    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    config = models.ForeignKey(
        BitwireIntegrationConfig,
        on_delete=models.CASCADE,
        related_name="tokens",
    )
    token = models.CharField(max_length=128, unique=True, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "payments"


class BitwireOrderSession(models.Model):
    """BitWire internalId and callback for one pay-in or pay-out."""

    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    config = models.ForeignKey(
        BitwireIntegrationConfig,
        on_delete=models.CASCADE,
        related_name="orders",
    )
    pay_in = models.OneToOneField(
        to="payments.PayIn",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="bitwire_session",
    )
    pay_out = models.OneToOneField(
        to="payments.PayOut",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="bitwire_session",
    )
    internal_id = models.CharField(max_length=64, db_index=True)
    operation_type = models.CharField(max_length=32, blank=True, default="")
    callback_url = models.TextField()
    cancelled_by_provider = models.BooleanField(default=False)
    last_notified_status = models.CharField(max_length=16, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "payments"
        constraints = [
            models.UniqueConstraint(
                fields=["config", "internal_id"],
                name="bitwire_order_internal_id_per_shop",
            ),
        ]
