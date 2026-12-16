"""
Django shell: мерчант pipaym — RUB PSB (трансгран), pay-in 7%.

Создаёт пользователя, Merchant, MerchantSolution (STD + FTD) на PSB,
лимиты 100–125000 ₽, API-креды. PaymentSystem PSB создаётся при отсутствии.

Запуск на сервере:
  docker compose exec -T app python manage.py shell < titanpay/basics/shell_create_pipaym_merchant.py

Env (опционально):
  PIPAYM_MERCHANT_USERNAME  (default pipaym)
  PIPAYM_MERCHANT_PASSWORD  (default Pipaym_PSB_2026!)
  PIPAYM_MDR_IN / PIPAYM_MDR_OUT  (default 7)
  PIPAYM_MIN_IN / PIPAYM_MAX_IN   (default 100 / 125000)
"""
from __future__ import annotations

import datetime
import os
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction
from rest_framework.authtoken.models import Token

from basics.models import Balance, Currency, Language, PaymentSystem, TrafficType
from merchant.models import Merchant, MerchantSolution
from payments.models import APIKeys
from trade.models import Address

MERCHANT_USERNAME = os.environ.get("PIPAYM_MERCHANT_USERNAME", "pipaym").strip() or "pipaym"
DEFAULT_PASSWORD = os.environ.get("PIPAYM_MERCHANT_PASSWORD", "Pipaym_PSB_2026!")
PS_NAME = "PSB"
TRAFFIC_NAME = "Standard"
MDR_IN = Decimal(os.environ.get("PIPAYM_MDR_IN", "7"))
MDR_OUT = Decimal(os.environ.get("PIPAYM_MDR_OUT", "7"))

LIMITS = {
    "min_limit_in": Decimal(os.environ.get("PIPAYM_MIN_IN", "100")),
    "max_limit_in": Decimal(os.environ.get("PIPAYM_MAX_IN", "125000")),
    "min_limit_out": Decimal(os.environ.get("PIPAYM_MIN_OUT", "100")),
    "max_limit_out": Decimal(os.environ.get("PIPAYM_MAX_OUT", "125000")),
}

PS_FIELDS = {
    "phone": {"regex": r"^.+$", "pattern": "phone"},
    "card_number": {"regex": r"^\d{13,19}$", "pattern": "card"},
    "owner": {"regex": r"^.+$", "pattern": "holder"},
    "bank": {"regex": r"^.+$", "pattern": "bank"},
}

PS_DEFAULTS = {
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
    "required_fields": PS_FIELDS,
}


def _deposit_address(username: str) -> str:
    try:
        from basics.utils import generate_address

        address = generate_address()
        if address:
            return address
    except Exception as exc:
        print(f"  ! crypto service unavailable ({exc}); placeholder address")
    return f"pipaym_{username}_{uuid.uuid4().hex[:16]}"


def ensure_psb(currency: Currency) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=PS_NAME, currency=currency).first()
    if ps is None:
        ps = PaymentSystem.objects.create(name=PS_NAME, currency=currency, **PS_DEFAULTS)
        print(f"  + PaymentSystem {PS_NAME} ({ps.id})")
        return ps
    changed = False
    if not ps.in_on:
        ps.in_on = True
        changed = True
    if not ps.required_fields:
        ps.required_fields = PS_FIELDS
        changed = True
    if changed:
        ps.save()
    print(f"  ~ PaymentSystem {PS_NAME} ({ps.id})")
    return ps


@transaction.atomic
def run(password: str = DEFAULT_PASSWORD) -> dict:
    print("=" * 60)
    print(f"pipaym — RUB / {PS_NAME} (mdr_in {MDR_IN}%, {LIMITS['min_limit_in']}–{LIMITS['max_limit_in']} ₽)")
    print("=" * 60)

    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name=TRAFFIC_NAME, defaults={"risk_level": 0})
    currency = Currency.objects.filter(symbol="RUB").first()
    if currency is None:
        raise SystemExit("Currency RUB not found")

    ps = ensure_psb(currency)

    email = f"{MERCHANT_USERNAME}@merchant.local"
    user, user_created = User.objects.get_or_create(
        username=MERCHANT_USERNAME,
        defaults={"email": email, "first_name": "PiPayM"},
    )
    if user_created:
        user.set_password(password)
        user.save()
        print(f"  + User {MERCHANT_USERNAME}")
    else:
        user.set_password(password)
        user.save(update_fields=["password"])
        print(f"  ~ User {MERCHANT_USERNAME} (password reset)")

    merchant_created = False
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
            telegram="@pipaym",
            phone="+70000000000",
        )
        Address.objects.create(balance=balance, address_public=_deposit_address(MERCHANT_USERNAME))
        merchant_created = True
        print(f"  + Merchant {merchant.id}")

    if not merchant.payment_systems.filter(pk=ps.pk).exists():
        merchant.payment_systems.add(ps)
        print(f"  + linked PS {PS_NAME}")
    else:
        print(f"  ~ PS {PS_NAME} already on merchant")

    for ftd in (False, True):
        sol, created = MerchantSolution.objects.get_or_create(
            merchant=merchant,
            payment_system=ps,
            ftd=ftd,
            defaults={
                "status": 1,
                "traffic": traffic,
                "mdr_in": MDR_IN,
                "mdr_out": MDR_OUT,
                "autoclose_arbitrage": False,
                **LIMITS,
            },
        )
        if not created:
            sol.status = 1
            sol.traffic = traffic
            sol.mdr_in = MDR_IN
            sol.mdr_out = MDR_OUT
            for key, value in LIMITS.items():
                setattr(sol, key, value)
            sol.save()
        print(f"  {'+' if created else '~'} MerchantSolution ftd={ftd} mdr_in={sol.mdr_in}%")

    api_key = APIKeys.create(merchant=merchant)
    Token.objects.filter(user=user).delete()
    token = Token.objects.create(user=user)
    if not (user_created or merchant_created):
        print("  ~ API keys re-issued")

    result = {
        "merchant_id": str(merchant.id),
        "username": MERCHANT_USERNAME,
        "password": password,
        "api_token": token.key,
        "private_key": str(api_key.private_key),
        "payment_system": PS_NAME,
        "mdr_in": str(MDR_IN),
        "min_limit_in": str(LIMITS["min_limit_in"]),
        "max_limit_in": str(LIMITS["max_limit_in"]),
    }

    print("\n" + "=" * 60)
    print("ГОТОВО — pipaym / PSB")
    print("=" * 60)
    print(f"  Merchant ID:    {result['merchant_id']}")
    print(f"  Логин кабинета: {result['username']}")
    print(f"  Пароль:         {result['password']}")
    print(f"  API Token:      {result['api_token']}")
    print(f"  Private key:    {result['private_key']}")
    print(f"  Pay-in MDR:     {MDR_IN}%")
    print(f"  Payment PS:     {PS_NAME}")
    print(f"  Limits in:      {LIMITS['min_limit_in']} – {LIMITS['max_limit_in']} ₽")
    print("\nH2H: POST /api/v1/payments/in/h2h/")
    print("  currency=RUB  payment_system=PSB  ftd=false")
    return result


run()
