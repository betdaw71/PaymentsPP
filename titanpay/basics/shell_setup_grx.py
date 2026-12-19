"""
Django shell: GRX shops and merchant cabinets.

  grx_ozon     OZONRUB   trader MDR 10.5%   rate Rapira (update_ps)
  grx_kzt_qr   QRKZTIP   trader MDR 9%      xe_markup 1.04
  smartpay     OZONRUB   merchant MDR 11%   same Rapira rate as the shop
  platinacash  QRKZTIP   merchant MDR 10%   xe_markup 1.05

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_grx.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_grx.py

Callback for both GRX shops:
  {PUBLIC_API_URL}/api/v1/webhooks/psp/grx/

Tokens are not in the PDF. Set before live traffic:
  GRX_OZON_TOKEN_ACCESS or GRX_OZON_LOGIN + GRX_OZON_OTP
  GRX_KZT_QR_TOKEN_ACCESS or GRX_KZT_QR_LOGIN + GRX_KZT_QR_OTP
  Methods: Ozon SBP_Ozon_Trans. KZT QR_KZT, then QR_KZT_1, then QR_KZT_2.
"""
from __future__ import annotations

import datetime
import os
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from rest_framework.authtoken.models import Token

from basics.models import (
    Balance,
    Currency,
    Language,
    PaymentDetails,
    PaymentDetailsGroup,
    PaymentSystem,
    Trader,
    TraderTeam,
    TraderTeamRates,
    TrafficType,
)
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant
from payments.grx_client import grx_callback_url
from payments.models import APIKeys
from trade.models import Address

def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}

SHOPS = (
    {
        "username": os.environ.get("GRX_OZON_TRADER_USERNAME", "grx_ozon"),
        "team": "GRX Ozon",
        "password": os.environ.get("GRX_OZON_TRADER_PASSWORD", "GrxOzon_2026!"),
        "currency": "RUB",
        "ps": os.environ.get("GRX_OZON_PS_NAME", "OZONRUB"),
        "mdr": Decimal("10.5"),
        "xe_markup": None,
        "min_in": Decimal("100"),
        "max_in": Decimal("150000"),
        "fields": {
            "card_number": {"regex": r"^\d{13,19}$", "pattern": "card"},
            "owner": {"regex": r"^.+$", "pattern": "holder"},
            "bank": {"regex": r"^.+$", "pattern": "bank"},
        },
    },
    {
        "username": os.environ.get("GRX_KZT_QR_TRADER_USERNAME", "grx_kzt_qr"),
        "team": "GRX KZT QR",
        "password": os.environ.get("GRX_KZT_QR_TRADER_PASSWORD", "GrxKztQr_2026!"),
        "currency": "KZT",
        "ps": os.environ.get("GRX_KZT_QR_PS_NAME", "QRKZTIP"),
        "mdr": Decimal("9"),
        "xe_markup": Decimal("1.04"),
        "min_in": Decimal("4000"),
        "max_in": Decimal("2000000"),
        "fields": {
            "qr_payload": {"regex": r"^.+$", "pattern": "QR"},
            "owner": {"regex": r"^.+$", "pattern": "holder"},
            "bank": {"regex": r"^.+$", "pattern": "bank"},
        },
    },
)

MERCHANTS = (
    {
        "username": os.environ.get("SMARTPAY_MERCHANT_USERNAME", "smartpay"),
        "password": os.environ.get("SMARTPAY_MERCHANT_PASSWORD", "SmartPay_2026!"),
        "ps": os.environ.get("GRX_OZON_PS_NAME", "OZONRUB"),
        "currency": "RUB",
        "mdr": Decimal("11"),
        "xe_markup": None,
        "phone": "+79000000111",
        "min_in": Decimal("100"),
        "max_in": Decimal("150000"),
    },
    {
        "username": os.environ.get("PLATINACASH_MERCHANT_USERNAME", "platinacash"),
        "password": os.environ.get("PLATINACASH_MERCHANT_PASSWORD", "PlatinaCash_2026!"),
        "ps": os.environ.get("GRX_KZT_QR_PS_NAME", "QRKZTIP"),
        "currency": "KZT",
        "mdr": Decimal("10"),
        "xe_markup": Decimal("1.05"),
        "phone": "+77000000111",
        "min_in": Decimal("4000"),
        "max_in": Decimal("2000000"),
    },
)


def _digits(n: int) -> str:
    return str(uuid.uuid4().int % 10**n).zfill(n)


def ensure_currency(symbol: str, title: str) -> Currency:
    currency, created = Currency.objects.get_or_create(symbol=symbol, defaults={"name": title})
    print(f"  {'+' if created else '~'} Currency {symbol}")
    return currency


def ensure_ps(currency: Currency, spec: dict) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=spec["ps"], currency=currency).first()
    defaults = {
        "usdt_exchange_rate": Decimal("100"),
        "expired_time_in": datetime.timedelta(minutes=10),
        "arbitrage_time_in": datetime.timedelta(minutes=30),
        "auto_close_amount": Decimal("-1"),
        "expired_time_out": datetime.timedelta(minutes=15),
        "confirm_time_out": datetime.timedelta(minutes=15),
        "constrain_time_out": datetime.timedelta(hours=4),
        "in_on": True,
        "out_on": False,
        "sbp_compatible": False,
        "required_fields": spec["fields"],
    }
    if ps is None:
        ps = PaymentSystem.objects.create(name=spec["ps"], currency=currency, **defaults)
        print(f"  + PaymentSystem {spec['ps']}")
        return ps
    ps.in_on = True
    ps.out_on = False
    ps.required_fields = spec["fields"]
    ps.save(update_fields=["in_on", "out_on", "required_fields"])
    print(f"  ~ PaymentSystem {spec['ps']}")
    return ps


def ensure_trader(spec: dict, language: Language) -> Trader:
    user, created = User.objects.get_or_create(
        username=spec["username"],
        defaults={"email": f"{spec['username']}@psp.local", "first_name": spec["team"]},
    )
    if created:
        user.set_password(spec["password"])
        user.save()
        print(f"  + user {spec['username']} password={spec['password']}")
    else:
        print(f"  ~ user {spec['username']}")
    team, team_created = TraderTeam.objects.get_or_create(
        name=spec["team"],
        defaults={"rate_in": spec["mdr"], "rate_out": spec["mdr"]},
    )
    if team_created:
        print(f"  + team {spec['team']}")
    trader = Trader.objects.filter(user=user).first()
    if trader is None:
        trader = Trader.objects.create(
            user=user,
            team=team,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("100000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            language=language,
            blocked=False,
            manual_mode=True,
            credit_limit=Decimal("50000"),
        )
        print(f"  + trader {spec['username']}")
    else:
        trader.team = team
        trader.manual_mode = True
        trader.blocked = False
        if (trader.credit_limit or 0) < Decimal("50000"):
            trader.credit_limit = Decimal("50000")
        trader.save(update_fields=["team", "manual_mode", "blocked", "credit_limit"])
        if trader.balance_usdt and trader.balance_usdt.amount < Decimal("100000"):
            trader.balance_usdt.amount = Decimal("100000")
            trader.balance_usdt.save(update_fields=["amount"])
        print(f"  ~ trader {spec['username']}")
    return trader


def ensure_group(trader: Trader, currency: Currency, ps: PaymentSystem, traffic: TrafficType, label: str):
    group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps, currency=currency).first()
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            owner=f"GRX virtual drop {label}",
            trader=trader,
            currency=currency,
            payment_system=ps,
            status=1,
            amount=Decimal("999999999"),
            in_active=True,
            out_active=False,
            min_amount_out=Decimal("100"),
            max_amount_out=Decimal("5000000"),
            work_type="by_card",
            deposit_number_on=False,
            amount_diff=0,
            deal_interval_sec=0,
            limit_per_period=Decimal("999999999"),
            current_volume=0,
            min_amount_in=0,
            auto_live=timezone.now(),
        )
        print(f"  + group {label}")
    else:
        group.status = 1
        group.in_active = True
        group.out_active = False
        group.amount = Decimal("999999999")
        group.save(update_fields=["status", "in_active", "out_active", "amount"])
        print(f"  ~ group {label}")
    if not group.allowed_traffic.filter(pk=traffic.pk).exists():
        group.allowed_traffic.add(traffic)
    if not PaymentDetails.objects.filter(group=group, status=1).exists():
        PaymentDetails.objects.create(
            group=group,
            status=1,
            amount=Decimal("999999999"),
            card_number=_digits(16),
            deposit_number=_digits(20),
            bank_name=label[:128],
            sberpay_enabled=False,
            sbp_enabled=False,
        )
        print(f"  + stub requisite {label}")
    return group


def ensure_merchant(spec: dict, language: Language, traffic: TrafficType, ps: PaymentSystem) -> None:
    user, created = User.objects.get_or_create(
        username=spec["username"],
        defaults={"email": f"{spec['username']}@merchant.local", "first_name": spec["username"]},
    )
    user.set_password(spec["password"])
    user.save(update_fields=["password"])
    print(f"  {'+' if created else '~'} merchant user {spec['username']}")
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
            telegram=f"@{spec['username']}",
            phone=spec["phone"],
        )
        Address.objects.create(balance=balance, address_public=f"{spec['username']}_{uuid.uuid4().hex[:16]}")
        print(f"  + merchant {merchant.id}")
        created = True
    merchant.payment_systems.add(ps)
    limits = {
        "min_limit_in": spec["min_in"],
        "max_limit_in": spec["max_in"],
        "min_limit_out": spec["min_in"],
        "max_limit_out": spec["max_in"],
    }
    ensure_merchant_solution(
        merchant,
        ps,
        traffic,
        overwrite_limits=True,
        overwrite_mdr=True,
        limits=limits,
        mdr_in=spec["mdr"],
        mdr_out=spec["mdr"],
    )
    if spec["xe_markup"] is not None:
        from merchant.models import MerchantSolution

        MerchantSolution.objects.filter(merchant=merchant, payment_system=ps, status=1).update(
            xe_markup=spec["xe_markup"]
        )
        print(f"  ~ xe_markup {spec['xe_markup']} on {spec['username']} {ps.name}")
    api_key = merchant.api_keys.filter(active=True).order_by("-created_at").first() if hasattr(merchant, "api_keys") else None
    if api_key is None:
        api_key = APIKeys.create(merchant=merchant)
        Token.objects.filter(user=user).delete()
        token = Token.objects.create(user=user)
    else:
        token, _ = Token.objects.get_or_create(user=user)
    rate = "Rapira" if spec["xe_markup"] is None else f"xe+{int((spec['xe_markup'] - 1) * 100)}"
    print(f"  --- {spec['username']} ---")
    print(f"  login:           {spec['username']}")
    print(f"  password:        {spec['password']}")
    print(f"  API token:       {token.key}")
    print(f"  private key:     {api_key.private_key}")
    print(f"  payment_system:  {ps.name}")
    print(f"  currency:        {spec['currency']}")
    print(f"  mdr:             {spec['mdr']}%")
    print(f"  rate:            {rate}")


def run() -> None:
    apply = _apply()
    print("=" * 60)
    print(f"GRX setup APPLY={int(apply)}")
    print(f"callback {grx_callback_url()}")
    print("=" * 60)
    if not apply:
        for spec in SHOPS:
            xe = spec["xe_markup"] or "rapira"
            print(f"  shop {spec['username']} {spec['ps']} mdr={spec['mdr']} rate={xe}")
        for spec in MERCHANTS:
            xe = spec["xe_markup"] or "rapira"
            print(f"  merchant {spec['username']} {spec['ps']} mdr={spec['mdr']} rate={xe}")
        print("Dry run. Re-run with APPLY=1.")
        return

    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    currencies = {
        "RUB": ensure_currency("RUB", "Russian Ruble"),
        "KZT": ensure_currency("KZT", "Kazakhstani Tenge"),
    }
    ps_by_name: dict[str, PaymentSystem] = {}
    with transaction.atomic():
        for spec in SHOPS:
            currency = currencies[spec["currency"]]
            ps = ensure_ps(currency, spec)
            ps_by_name[spec["ps"]] = ps
            trader = ensure_trader(spec, language)
            rate, _ = TraderTeamRates.objects.get_or_create(
                team=trader.team,
                payment_system=ps,
                defaults={"mdr_in": spec["mdr"], "mdr_out": spec["mdr"], "xe_markup": spec["xe_markup"]},
            )
            rate.mdr_in = spec["mdr"]
            rate.mdr_out = spec["mdr"]
            rate.xe_markup = spec["xe_markup"]
            rate.save(update_fields=["mdr_in", "mdr_out", "xe_markup"])
            print(f"  ~ team rate {spec['username']} mdr_in={spec['mdr']} xe={spec['xe_markup']}")
            ensure_group(trader, currency, ps, traffic, spec["ps"])
        for spec in MERCHANTS:
            ensure_merchant(spec, language, traffic, ps_by_name[spec["ps"]])
    print("Done.")
    print("Put token_access (or login+otp) for both shops into .env and rebuild app.")
    print(f"Give GRX this callback URL: {grx_callback_url()}")


run()
