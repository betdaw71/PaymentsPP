"""Кабинет guten: TBank → Узбекистан (UZS) через PiPay, ставка 9.3%.

Invoice:
  payment_system: TBank
  currency: RUB
  cross_border_currency: UZS
Шоп-метод PiPay: m2tbank. Ставка шопа TBank 9%, мерчанту 9.3%.

Сначала должен стоять шоп: shell_setup_pipay.py с APPLY=1.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_guten.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_guten.py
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
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant, MerchantSolution
from payments.models import APIKeys
from payments.pipay_client import TRADER_MDR, pipay_method_for, pipay_trader_username
from trade.models import Address

MERCHANT_USERNAME = os.environ.get("GUTEN_USERNAME", "guten").strip() or "guten"
DEFAULT_PASSWORD = os.environ.get("GUTEN_PASSWORD", "Guten_2026!")
PS_NAME = "TBank"
GEO = "UZS"
MDR = Decimal(os.environ.get("GUTEN_MDR", "9.3") or "9.3")
LIMITS = {
    "min_limit_in": Decimal(os.environ.get("GUTEN_MIN_IN", "100")),
    "max_limit_in": Decimal(os.environ.get("GUTEN_MAX_IN", "150000")),
    "min_limit_out": Decimal(os.environ.get("GUTEN_MIN_OUT", "100")),
    "max_limit_out": Decimal(os.environ.get("GUTEN_MAX_OUT", "150000")),
}
PS_FIELDS = {
    "phone": {"regex": r"^.+$", "pattern": "phone"},
    "card_number": {"regex": r"^\d{13,19}$", "pattern": "card"},
    "owner": {"regex": r"^.+$", "pattern": "holder"},
    "bank": {"regex": r"^.+$", "pattern": "bank"},
    "payment_form_url": {"regex": r"^https?://.+$", "pattern": "url"},
}


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def _deposit_address(username: str) -> str:
    try:
        from basics.utils import generate_address

        address = generate_address()
        if address:
            return address
    except Exception as exc:
        print(f"  ! crypto service unavailable ({exc}); placeholder address")
    return f"guten_{username}_{uuid.uuid4().hex[:16]}"


def _ensure_ps(currency: Currency) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=PS_NAME, currency=currency).first()
    defaults = {
        "usdt_exchange_rate": Decimal("100"),
        "expired_time_in": datetime.timedelta(minutes=15),
        "arbitrage_time_in": datetime.timedelta(minutes=30),
        "auto_close_amount": Decimal("-1"),
        "expired_time_out": datetime.timedelta(minutes=15),
        "confirm_time_out": datetime.timedelta(minutes=15),
        "constrain_time_out": datetime.timedelta(hours=4),
        "in_on": True,
        "out_on": False,
        "sbp_compatible": True,
        "required_fields": PS_FIELDS,
    }
    if ps is None:
        ps = PaymentSystem.objects.create(name=PS_NAME, currency=currency, **defaults)
        print(f"  + PaymentSystem {PS_NAME}")
        return ps
    ps.in_on = True
    if not ps.required_fields:
        ps.required_fields = PS_FIELDS
        ps.save(update_fields=["in_on", "required_fields"])
    else:
        ps.save(update_fields=["in_on"])
    print(f"  ~ PaymentSystem {PS_NAME}")
    return ps


def run(password: str = DEFAULT_PASSWORD) -> dict:
    apply = _apply()
    shop = pipay_method_for(PS_NAME, GEO)
    shop_mdr = TRADER_MDR.get(PS_NAME, Decimal("9"))
    print("=" * 60)
    print(f"guten / TBank / {GEO}  mdr {MDR}%  APPLY={int(apply)}")
    print(f"PiPay method {shop[0] if shop else 'missing'}  shop {shop_mdr}%")
    print("=" * 60)
    if not apply:
        print(f"  merchant {MERCHANT_USERNAME} {PS_NAME} {GEO} {MDR}%")
        print("Dry run. Re-run with APPLY=1.")
        return {}

    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    currency, _ = Currency.objects.get_or_create(symbol="RUB", defaults={"name": "Russian Ruble"})

    with transaction.atomic():
        ps = _ensure_ps(currency)
        trader_name = pipay_trader_username()
        if User.objects.filter(username__iexact=trader_name).exists():
            print(f"  ~ PiPay trader {trader_name} present")
        else:
            print(f"  ! PiPay trader {trader_name} missing — run shell_setup_pipay.py with APPLY=1")

        email = f"{MERCHANT_USERNAME}@merchant.local"
        user, user_created = User.objects.get_or_create(
            username=MERCHANT_USERNAME,
            defaults={"email": email, "first_name": "Guten"},
        )
        if user_created:
            user.set_password(password)
            user.save()
            print(f"  + User {MERCHANT_USERNAME}")
        else:
            if password:
                user.set_password(password)
                user.save(update_fields=["password"])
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
                phone="+79000000231",
            )
            Address.objects.create(balance=balance, address_public=_deposit_address(MERCHANT_USERNAME))
            print(f"  + Merchant {merchant.id}")

        merchant.payment_systems.add(ps)
        ensure_merchant_solution(
            merchant,
            ps,
            traffic,
            overwrite_limits=True,
            overwrite_mdr=True,
            limits=LIMITS,
            mdr_in=MDR,
            mdr_out=MDR,
        )
        MerchantSolution.objects.filter(merchant=merchant, payment_system=ps, status=1).update(
            mdr_in=MDR,
            mdr_out=MDR,
        )

        api_key = merchant.api_keys.filter(active=True).order_by("-created_at").first()
        if api_key is None:
            api_key = APIKeys.create(merchant=merchant)
            Token.objects.filter(user=user).delete()
            token = Token.objects.create(user=user)
            fresh = True
        else:
            token, _ = Token.objects.get_or_create(user=user)
            fresh = False

    print("\n" + "=" * 60)
    print("ГОТОВО — guten")
    print("=" * 60)
    print(f"  login:                 {MERCHANT_USERNAME}")
    if user_created or password:
        print(f"  password:              {password}")
    print(f"  API token:             {token.key}")
    if fresh:
        print(f"  private key:           {api_key.private_key}")
    else:
        print("  private key:           (уже был, повторно не печатается)")
    print(f"  payment_system:        {PS_NAME}")
    print("  currency:              RUB")
    print(f"  cross_border_currency: {GEO}")
    print(f"  PiPay method:          {(shop or ('m2tbank', 'tbank'))[0]}")
    print(f"  MDR:                   {MDR}%")
    print(f"  limits in              {LIMITS['min_limit_in']}–{LIMITS['max_limit_in']}")
    print("  POST /api/v1/payments/in/")
    return {
        "merchant_id": str(merchant.id),
        "token": token.key,
        "private_key": str(api_key.private_key) if fresh else "",
        "mdr": str(MDR),
    }


run()
