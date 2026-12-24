"""Кабинет SberObmen.

  Ozon + cross_border_currency=VND   10%   PiPay m2onvnd
  PSB, Uralsib, Gazprombank          7.5%
  лимиты pay-in от 100 RUB

Сначала должен стоять шоп: shell_setup_pipay.py с APPLY=1.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_sberobmen.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_sberobmen.py

Повторный запуск не меняет пароль и не перевыпускает ключи.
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
from merchant.models import Merchant, MerchantGeoMdr, MerchantSolution
from payments.models import APIKeys
from payments.pipay_client import TRADER_MDR, pipay_method_for, pipay_trader_username
from trade.models import Address

MERCHANT_USERNAME = os.environ.get("SBEROBMEN_USERNAME", "SberObmen").strip() or "SberObmen"
DEFAULT_PASSWORD = os.environ.get("SBEROBMEN_PASSWORD", "SberObmen_2026!")
PS_NAME = "Ozon"
GEO = "VND"
MDR = Decimal(os.environ.get("SBEROBMEN_MDR", "10") or "10")
BANK_PS_NAMES = ("PSB", "Uralsib", "Gazprombank")
BANK_MDR = Decimal(os.environ.get("SBEROBMEN_BANK_MDR", "7.5") or "7.5")
LIMITS = {
    "min_limit_in": Decimal(os.environ.get("SBEROBMEN_MIN_IN", "100")),
    "max_limit_in": Decimal(os.environ.get("SBEROBMEN_MAX_IN", "150000")),
    "min_limit_out": Decimal(os.environ.get("SBEROBMEN_MIN_OUT", "100")),
    "max_limit_out": Decimal(os.environ.get("SBEROBMEN_MAX_OUT", "150000")),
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
    return f"sberobmen_{username}_{uuid.uuid4().hex[:16]}"


def _ensure_pipay_ozon_group(trader, currency: Currency, ps: PaymentSystem, traffic: TrafficType) -> None:
    from django.utils import timezone

    from basics.models import PaymentDetails, PaymentDetailsGroup

    if not getattr(trader, "manual_mode", False):
        trader.manual_mode = True
        trader.save(update_fields=["manual_mode"])
    group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps, currency=currency).first()
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            owner=f"PiPay {ps.name}",
            trader=trader,
            currency=currency,
            payment_system=ps,
            status=1,
            amount=Decimal("999999999"),
            in_active=True,
            out_active=False,
            work_type="by_card",
            limit_per_period=Decimal("999999999"),
            auto_live=timezone.now(),
        )
        print(f"  + PiPay group {ps.name}")
    else:
        group.status = 1
        group.in_active = True
        group.auto_live = timezone.now()
        group.save(update_fields=["status", "in_active", "auto_live"])
        print(f"  ~ PiPay group {ps.name}")
    if not group.allowed_traffic.filter(pk=traffic.pk).exists():
        group.allowed_traffic.add(traffic)
    if not PaymentDetails.objects.filter(group=group, status=1).exists():
        PaymentDetails.objects.create(
            group=group,
            status=1,
            amount=Decimal("999999999"),
            card_number="4111111111111111",
            deposit_number="1" * 20,
            bank_name=ps.name,
            sberpay_enabled=False,
            sbp_enabled=False,
        )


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
    shop_mdr = TRADER_MDR.get(PS_NAME, Decimal("11.2"))
    print("=" * 60)
    print(f"SberObmen / Ozon / {GEO}  mdr {MDR}%  APPLY={int(apply)}")
    print(f"PiPay method {shop[0] if shop else 'missing'}  shop {shop_mdr}%")
    print(f"banks {', '.join(BANK_PS_NAMES)}  mdr {BANK_MDR}%  min {LIMITS['min_limit_in']}")
    print("=" * 60)
    if not apply:
        print(f"  merchant {MERCHANT_USERNAME} {PS_NAME} {GEO} {MDR}%")
        print(f"  merchant {MERCHANT_USERNAME} banks {BANK_MDR}%")
        print("Dry run. Re-run with APPLY=1.")
        return {}

    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    currency, _ = Currency.objects.get_or_create(symbol="RUB", defaults={"name": "Russian Ruble"})
    missing_banks = [
        name
        for name in BANK_PS_NAMES
        if not PaymentSystem.objects.filter(name=name, currency=currency).exists()
    ]
    if missing_banks:
        raise SystemExit("ERROR: нет PaymentSystem " + ", ".join(missing_banks))

    with transaction.atomic():
        ps = _ensure_ps(currency)
        bank_systems = [
            PaymentSystem.objects.get(name=name, currency=currency) for name in BANK_PS_NAMES
        ]
        for bank_ps in bank_systems:
            if not bank_ps.in_on:
                bank_ps.in_on = True
                bank_ps.save(update_fields=["in_on"])
            print(f"  ~ PaymentSystem {bank_ps.name}")
        trader_name = pipay_trader_username()
        pipay_user = User.objects.filter(username__iexact=trader_name).select_related("trader").first()
        if pipay_user is not None and hasattr(pipay_user, "trader"):
            print(f"  ~ PiPay trader {trader_name} present")
            _ensure_pipay_ozon_group(pipay_user.trader, currency, ps, traffic)
        else:
            print(f"  ! PiPay trader {trader_name} missing — run shell_setup_pipay.py with APPLY=1")
        if MDR < shop_mdr:
            print(
                f"  ~ Ozon {GEO} {MDR}% is below PiPay shop {shop_mdr}%; "
                "margin filter still routes this corridor to PiPay"
            )

        email = f"{MERCHANT_USERNAME}@merchant.local"
        user = User.objects.filter(username__iexact=MERCHANT_USERNAME).first()
        user_created = user is None
        if user_created:
            user = User.objects.create(
                username=MERCHANT_USERNAME,
                email=email,
                first_name="SberObmen",
            )
            user.set_password(password)
            user.save()
            print(f"  + User {MERCHANT_USERNAME}")
        else:
            print(f"  ~ User {user.username}")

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
                phone="+79000000232",
            )
            Address.objects.create(balance=balance, address_public=_deposit_address(MERCHANT_USERNAME))
            print(f"  + Merchant {merchant.id}")

        merchant.deferred_invoice = True
        merchant.save(update_fields=["deferred_invoice"])
        print("  ~ deferred_invoice on (antispam redirect)")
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
            min_limit_in=LIMITS["min_limit_in"],
            max_limit_in=LIMITS["max_limit_in"],
        )
        MerchantGeoMdr.objects.update_or_create(
            merchant=merchant,
            payment_system=ps,
            cross_border_currency=GEO,
            defaults={"mdr_in": MDR},
        )
        print(f"  ~ MerchantGeoMdr {PS_NAME} {GEO} {MDR}%")
        for bank_ps in bank_systems:
            merchant.payment_systems.add(bank_ps)
            ensure_merchant_solution(
                merchant,
                bank_ps,
                traffic,
                overwrite_limits=True,
                overwrite_mdr=True,
                limits=LIMITS,
                mdr_in=BANK_MDR,
                mdr_out=BANK_MDR,
            )
            MerchantSolution.objects.filter(merchant=merchant, payment_system=bank_ps, status=1).update(
                mdr_in=BANK_MDR,
                mdr_out=BANK_MDR,
                min_limit_in=LIMITS["min_limit_in"],
                max_limit_in=LIMITS["max_limit_in"],
            )

        api_key = merchant.api_keys.filter(active=True).order_by("-created_at").first()
        token = Token.objects.filter(user=user).first()
        if not user_created and (api_key is None or token is None):
            raise SystemExit("ERROR: SberObmen token or private key missing, keys were not created")
        if api_key is None:
            api_key = APIKeys.create(merchant=merchant)
        if token is None:
            token = Token.objects.create(user=user)

    print("\n" + "=" * 60)
    print("ГОТОВО — SberObmen")
    print("=" * 60)
    print(f"  login:                 {user.username}")
    if user_created:
        print(f"  password:              {password}")
    else:
        print("  password:              unchanged")
    print(f"  API token:             {token.key}")
    print(f"  private key:           {api_key.private_key}")
    print(f"  payment_system:        {PS_NAME} + cross_border_currency={GEO}")
    print(f"  payment_system:        {' | '.join(BANK_PS_NAMES)}")
    print("  currency:              RUB")
    print(f"  PiPay method:          {(shop or ('m2onvnd', 'ozon'))[0]}")
    print(f"  deferred invoice:      yes (create on page open)")
    print(f"  MDR Ozon {GEO}:         {MDR}%")
    print(f"  MDR banks:             {BANK_MDR}%")
    print(f"  limits in              {LIMITS['min_limit_in']}–{LIMITS['max_limit_in']}")
    print("  POST https://api.avapay.net/api/v1/payments/in/h2h/")
    print("  POST https://api.avapay.net/api/v1/payments/in/invoice/")
    return {
        "merchant_id": str(merchant.id),
        "token": token.key,
        "private_key": str(api_key.private_key),
        "password": password if user_created else "",
        "mdr": str(MDR),
        "bank_mdr": str(BANK_MDR),
        "username": user.username,
    }


run()
