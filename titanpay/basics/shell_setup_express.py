"""Кабинет мерчанта Express и контракт обменника.

Express ходит на https://api.avapay.net :
  GET  /api/v1/payment_settings/
  POST /api/v1/exchange/
  GET  /api/v1/exchange/<id>/
  POST /api/v1/exchange/<id>/cancel/
  POST /api/v1/exchange/<id>/upload-receipt/
  GET  /api/v1/balance/
  POST /api/v1/balance/withdrawal/
  GET  /api/v1/balance/withdrawal/

Заголовок: Authorization: Bearer <токен>
Вебхук к ним: тело как Python json.dumps, заголовок SIGN.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_express.py
"""
from __future__ import annotations

import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction

from basics.models import Balance, Language
from merchant.models import Merchant
from payments.integrations.express.models import ExpressIntegrationConfig, ExpressMethod
from trade.models import Address

MERCHANT_USERNAME = os.environ.get("EXPRESS_MERCHANT_USERNAME", "express")
DEFAULT_PASSWORD = os.environ.get("EXPRESS_MERCHANT_PASSWORD", "Express_Merchant_2026!")
BEARER = os.environ.get("EXPRESS_BEARER_TOKEN", "OhivSjzJNObuq7bqCM-CmkUfbYHKZOsYneeXq_rc3aw")
SIGN_SECRET = os.environ.get("EXPRESS_WEBHOOK_SECRET", "93af69d585508456d51e3fef478acf38a3ef34f63ce468885a140c71ce1f2012")

METHODS = (
    {
        "code": "rub-card",
        "currency": "RUB",
        "kind": ExpressMethod.KIND_CARD,
        "payment_system_name": "C2C",
        "min_amount": Decimal("1000"),
        "max_amount": Decimal("150000"),
        "total_fee": Decimal("8"),
    },
    {
        "code": "rub-sbp",
        "currency": "RUB",
        "kind": ExpressMethod.KIND_SBP,
        "payment_system_name": "SBP",
        "min_amount": Decimal("1000"),
        "max_amount": Decimal("150000"),
        "total_fee": Decimal("8"),
    },
    {
        "code": "rub-transgran-tjs",
        "currency": "RUB",
        "kind": ExpressMethod.KIND_TRANSGRAN,
        "payment_system_name": "Ozon",
        "min_amount": Decimal("1000"),
        "max_amount": Decimal("150000"),
        "total_fee": Decimal("8.5"),
    },
)


def _deposit_address(username: str) -> str:
    try:
        from basics.utils import generate_address

        address = generate_address()
        if address:
            return address
    except Exception as exc:
        print(f"  ! crypto service unavailable ({exc}); placeholder address")
    return f"express_{username}"


@transaction.atomic
def run(password: str = DEFAULT_PASSWORD) -> dict:
    print("=" * 60)
    print("Express — exchanger API")
    print("=" * 60)
    language, _ = Language.objects.get_or_create(name="English")
    user, created = User.objects.get_or_create(
        username=MERCHANT_USERNAME,
        defaults={"email": f"{MERCHANT_USERNAME}@merchant.local", "first_name": "Express"},
    )
    if created:
        user.set_password(password)
        user.save()
        print(f"  + user {MERCHANT_USERNAME}")
    else:
        print(f"  ~ user {MERCHANT_USERNAME}")

    if hasattr(user, "merchant"):
        merchant = user.merchant
        print(f"  ~ merchant {merchant.id}")
    else:
        balance = Balance.objects.create(type=0, amount=Decimal("0"))
        frozen = Balance.objects.create(type=1, amount=Decimal("0"))
        merchant = Merchant.objects.create(
            user=user,
            language=language,
            balance=balance,
            frozen_balance=frozen,
            telegram="@express",
            phone="+79000000002",
        )
        Address.objects.create(balance=balance, address_public=_deposit_address(MERCHANT_USERNAME))
        print(f"  + merchant {merchant.id}")

    config = ExpressIntegrationConfig.objects.filter(merchant=merchant).first()
    if config is None:
        config = ExpressIntegrationConfig.objects.create(
            merchant=merchant,
            bearer_token=BEARER,
            webhook_secret=SIGN_SECRET,
            active=True,
        )
        print("  + express credentials")
    else:
        config.bearer_token = BEARER
        config.webhook_secret = SIGN_SECRET
        config.active = True
        config.save(update_fields=["bearer_token", "webhook_secret", "active", "updated_at"])
        print("  ~ express credentials refreshed")

    for row in METHODS:
        method, made = ExpressMethod.objects.update_or_create(
            config=config,
            code=row["code"],
            defaults={**row, "usdt_rate": Decimal("100"), "receipt_required": False, "active": True},
        )
        print(f"  {'+' if made else '~'} method {method.code} fee {method.total_fee}%")

    print("\nАдрес API")
    print("  https://api.avapay.net")
    print("Токен (Bearer)")
    print(f"  {config.bearer_token}")
    print("Секрет подписи")
    print(f"  {config.webhook_secret}")
    print("Отмена заявки: включена")
    print("Подпись вебхука: Заголовок SIGN")
    print(f"Логин кабинета: {MERCHANT_USERNAME}")
    print(f"Пароль кабинета: {password}")
    return {"merchant_id": str(merchant.id), "bearer_token": config.bearer_token}


run()
