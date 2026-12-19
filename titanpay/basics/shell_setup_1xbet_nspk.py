"""Кабинет 1xbet: nspkmt (НСПК QR) и psb (ПСБ трансгран).

1xbet ходит как мерчант по спецификации PSP:
  POST /api/v1/integrations/1xbet/deposit/
  GET  /api/v1/integrations/1xbet/transactions/<transaction_id>/
  POST /api/v1/integrations/1xbet/withdrawal/
Заголовки: x-api-key, x-signature = HMAC-SHA256 hex от сырого тела (для GET тело пустое).

Методы в их запросе, валюта RUB:
  nspkmt — NSPKQR, MDR 16%, только депозит
  psb    — PSB трансгран (Таджикистан), MDR 9%, только депозит
Ссылку НСПК выдаёт кабинет Fynzah (basics/shell_setup_fynzah.py). Пока группы нет, депозит вернёт 400.

Запуск:
  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_1xbet_nspk.py
"""
from __future__ import annotations

import datetime
import os
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction

from basics.models import Balance, Currency, Language, PaymentSystem, TrafficType
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant
from payments.integrations.melbet.models import MelbetIntegrationConfig
from trade.models import Address

MERCHANT_USERNAME = os.environ.get("XBET_MERCHANT_USERNAME", "1xbet")
DEFAULT_PASSWORD = os.environ.get("XBET_MERCHANT_PASSWORD", "OneXbet_Merchant_2026!")
PS_NAME = os.environ.get("XBET_NSPK_PS_NAME", "NSPKQR")
PSB_NAME = os.environ.get("XBET_PSB_PS_NAME", "PSB")
NSPK_MDR = Decimal(os.environ.get("XBET_NSPK_MDR", "16") or "16")
PSB_MDR = Decimal(os.environ.get("XBET_PSB_MDR", "9") or "9")
METHOD_MAP = {
    "nspkmt": {"payment_system": PS_NAME, "currency": "RUB"},
    "nspkmt_rub": {"payment_system": PS_NAME, "currency": "RUB"},
    "psb": {"payment_system": PSB_NAME, "currency": "RUB"},
    "psb_rub": {"payment_system": PSB_NAME, "currency": "RUB"},
    "psb_transgran": {"payment_system": PSB_NAME, "currency": "RUB"},
    "default_rub": {"payment_system": PS_NAME, "currency": "RUB"},
}
LIMITS = {
    "min_limit_in": Decimal(os.environ.get("XBET_RUB_MIN_IN", "100")),
    "max_limit_in": Decimal(os.environ.get("XBET_RUB_MAX_IN", "150000")),
    "min_limit_out": Decimal(os.environ.get("XBET_RUB_MIN_OUT", "100")),
    "max_limit_out": Decimal(os.environ.get("XBET_RUB_MAX_OUT", "150000")),
}
PSB_LIMITS = {
    "min_limit_in": Decimal(os.environ.get("XBET_PSB_MIN_IN", "100")),
    "max_limit_in": Decimal(os.environ.get("XBET_PSB_MAX_IN", "125000")),
    "min_limit_out": Decimal(os.environ.get("XBET_PSB_MIN_OUT", "100")),
    "max_limit_out": Decimal(os.environ.get("XBET_PSB_MAX_OUT", "125000")),
}
PSB_FIELDS = {
    "phone": {"regex": r"^.+$", "pattern": "phone"},
    "card_number": {"regex": r"^\d{13,19}$", "pattern": "card"},
    "owner": {"regex": r"^.+$", "pattern": "holder"},
    "bank": {"regex": r"^.+$", "pattern": "bank"},
}


def _deposit_address(username: str) -> str:
    try:
        from basics.utils import generate_address

        address = generate_address()
        if address:
            return address
    except Exception as exc:
        print(f"  ! crypto service unavailable ({exc}); placeholder address")
    return f"xbet_{username}_{uuid.uuid4().hex[:16]}"


@transaction.atomic
def run(password: str = DEFAULT_PASSWORD) -> dict:
    print("=" * 60)
    print(f"{MERCHANT_USERNAME} — nspkmt {NSPK_MDR}% / psb {PSB_MDR}%")
    print("=" * 60)

    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    currency, _ = Currency.objects.get_or_create(symbol="RUB", defaults={"name": "Russian Ruble"})

    ps, created = PaymentSystem.objects.get_or_create(
        name=PS_NAME,
        currency=currency,
        defaults={
            "usdt_exchange_rate": Decimal("100"),
            "expired_time_in": datetime.timedelta(minutes=15),
            "arbitrage_time_in": datetime.timedelta(minutes=30),
            "auto_close_amount": Decimal("-1"),
            "expired_time_out": datetime.timedelta(minutes=15),
            "confirm_time_out": datetime.timedelta(minutes=15),
            "constrain_time_out": datetime.timedelta(hours=4),
            "in_on": True,
            "out_on": False,
            "sbp_compatible": False,
            "required_fields": {
                "qr_payload": {"regex": r"^https://.+$", "pattern": "NSPK QR link"},
            },
        },
    )
    if not created and not ps.in_on:
        ps.in_on = True
        ps.save(update_fields=["in_on"])
    print(f"  {'+' if created else '~'} PaymentSystem {PS_NAME}")

    psb, psb_created = PaymentSystem.objects.get_or_create(
        name=PSB_NAME,
        currency=currency,
        defaults={
            "usdt_exchange_rate": Decimal("100"),
            "expired_time_in": datetime.timedelta(minutes=15),
            "arbitrage_time_in": datetime.timedelta(minutes=30),
            "auto_close_amount": Decimal("-1"),
            "expired_time_out": datetime.timedelta(minutes=15),
            "confirm_time_out": datetime.timedelta(minutes=15),
            "constrain_time_out": datetime.timedelta(hours=4),
            "in_on": True,
            "out_on": False,
            "sbp_compatible": False,
            "required_fields": PSB_FIELDS,
        },
    )
    if not psb_created:
        fields = []
        if not psb.in_on:
            psb.in_on = True
            fields.append("in_on")
        if not psb.required_fields:
            psb.required_fields = PSB_FIELDS
            fields.append("required_fields")
        if fields:
            psb.save(update_fields=fields)
    print(f"  {'+' if psb_created else '~'} PaymentSystem {PSB_NAME}")

    email = f"{MERCHANT_USERNAME}@merchant.local"
    user, user_created = User.objects.get_or_create(
        username=MERCHANT_USERNAME,
        defaults={"email": email, "first_name": "1xbet"},
    )
    if user_created:
        user.set_password(password)
        user.save()
        print(f"  + User {MERCHANT_USERNAME}")
    else:
        print(f"  ~ User {MERCHANT_USERNAME}")

    if hasattr(user, "merchant"):
        merchant = user.merchant
        print(f"  ~ Merchant {merchant.id}")
    else:
        balance = Balance.objects.create(type=0, amount=Decimal("0"))
        frozen = Balance.objects.create(type=1, amount=Decimal("0"))
        merchant = Merchant.objects.create(
            user=user,
            language=language,
            balance=balance,
            frozen_balance=frozen,
            telegram=f"@{MERCHANT_USERNAME}",
            phone="+79000000001",
        )
        Address.objects.create(balance=balance, address_public=_deposit_address(MERCHANT_USERNAME))
        print(f"  + Merchant {merchant.id}")

    ensure_merchant_solution(
        merchant,
        ps,
        traffic,
        overwrite_limits=True,
        overwrite_mdr=True,
        limits=LIMITS,
        mdr_in=NSPK_MDR,
        mdr_out=NSPK_MDR,
    )
    ensure_merchant_solution(
        merchant,
        psb,
        traffic,
        overwrite_limits=True,
        overwrite_mdr=True,
        limits=PSB_LIMITS,
        mdr_in=PSB_MDR,
        mdr_out=PSB_MDR,
    )

    config = MelbetIntegrationConfig.objects.filter(merchant=merchant).first()
    fresh_keys = None
    if config is None:
        public_key, secret_key = MelbetIntegrationConfig.generate_keys()
        config = MelbetIntegrationConfig.objects.create(
            merchant=merchant,
            public_key=public_key,
            secret_key=secret_key,
            active=True,
            method_map=METHOD_MAP,
            default_ftd=False,
        )
        fresh_keys = (public_key, secret_key)
        print("  + integration keys")
    else:
        method_map = dict(config.method_map or {})
        method_map.update(METHOD_MAP)
        config.method_map = method_map
        config.active = True
        config.save(update_fields=["method_map", "active", "updated_at"])
        print("  ~ integration keys left as they are")

    print("\n" + "=" * 60)
    print("ГОТОВО — 1xbet")
    print("=" * 60)
    print("  POST /api/v1/integrations/1xbet/deposit/")
    print("  GET  /api/v1/integrations/1xbet/transactions/<transaction_id>/")
    print(f"  method: nspkmt   currency: RUB   MDR {NSPK_MDR}%   PS {PS_NAME}")
    print(f"  method: psb      currency: RUB   MDR {PSB_MDR}%   PS {PSB_NAME} (трансгран)")
    print(f"  x-api-key: {config.public_key}")
    if fresh_keys:
        print(f"  secret:    {fresh_keys[1]}")
        print(f"  password:  {password}")
    else:
        print("  secret:    (уже был, повторно не печатается)")
    print("  Подпись: HMAC-SHA256 от сырого JSON, hex, заголовок x-signature.")
    print(f"  nspkmt: группа {PS_NAME}, в qr_payload ссылка https://qr.nspk.ru/...")
    print(f"  psb:    форма ПСБ трансгран, банки Таджикистана")
    return {"merchant_id": str(merchant.id), "public_key": config.public_key}


run()
