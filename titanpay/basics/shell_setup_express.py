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

Методы Ozon / TBank идут на PiPay (payment_system Ozon|TBank + cross_border_currency).
PSB / Uralsib / Gazprombank — трансгран TJS.
KZT: kzt-c2c и kzt-c2ckzt отдают карту, kzt-phonekzt — телефон.
Сначала поднимите шоп: shell_setup_pipay.py с APPLY=1.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_express.py
"""
from __future__ import annotations

import datetime
import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction

from basics.models import Balance, Currency, Language, PaymentSystem, TrafficType
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant
from payments.integrations.express.models import ExpressIntegrationConfig, ExpressMethod
from trade.models import Address

MERCHANT_USERNAME = os.environ.get("EXPRESS_MERCHANT_USERNAME", "express")
DEFAULT_PASSWORD = os.environ.get("EXPRESS_MERCHANT_PASSWORD", "Express_Merchant_2026!")
BEARER = os.environ.get("EXPRESS_BEARER_TOKEN", "OhivSjzJNObuq7bqCM-CmkUfbYHKZOsYneeXq_rc3aw")
SIGN_SECRET = os.environ.get("EXPRESS_WEBHOOK_SECRET", "93af69d585508456d51e3fef478acf38a3ef34f63ce468885a140c71ce1f2012")

# Express merchant rates (also MerchantSolution.mdr_in).
EXPRESS_MDR = {
    "TBank": Decimal("11.5"),
    "Ozon": Decimal("13"),
    "PSB": Decimal("9"),
    "Uralsib": Decimal("9"),
    "Gazprombank": Decimal("9"),
}
EXPRESS_KZT_LOCAL_MDR = Decimal("14")
EXPRESS_KZT_TRANSGRAN_MDR = Decimal("12")
KZT_LOCAL_LIMITS = {
    "min_limit_in": Decimal("20000"),
    "max_limit_in": Decimal("500000"),
    "min_limit_out": Decimal("20000"),
    "max_limit_out": Decimal("500000"),
}
KZT_TRANSGRAN_LIMITS = {
    "min_limit_in": Decimal("3000"),
    "max_limit_in": Decimal("500000"),
    "min_limit_out": Decimal("3000"),
    "max_limit_out": Decimal("500000"),
}
KZT_SOLUTION = {
    "C2C": (EXPRESS_KZT_LOCAL_MDR, KZT_LOCAL_LIMITS),
    "PHONEKZT": (EXPRESS_KZT_LOCAL_MDR, KZT_LOCAL_LIMITS),
    "C2CKZT": (EXPRESS_KZT_TRANSGRAN_MDR, KZT_TRANSGRAN_LIMITS),
}

METHODS = (
    {
        "code": "rub-card",
        "currency": "RUB",
        "kind": ExpressMethod.KIND_CARD,
        "payment_system_name": "C2C",
        "cross_border_currency": "",
        "min_amount": Decimal("1000"),
        "max_amount": Decimal("150000"),
        "total_fee": Decimal("8"),
    },
    {
        "code": "rub-sbp",
        "currency": "RUB",
        "kind": ExpressMethod.KIND_SBP,
        "payment_system_name": "SBP",
        "cross_border_currency": "",
        "min_amount": Decimal("1000"),
        "max_amount": Decimal("150000"),
        "total_fee": Decimal("8"),
    },
    {
        "code": "rub-ozon",
        "currency": "RUB",
        "kind": ExpressMethod.KIND_TRANSGRAN,
        "payment_system_name": "Ozon",
        "cross_border_currency": "UZS",
        "min_amount": Decimal("100"),
        "max_amount": Decimal("150000"),
        "total_fee": EXPRESS_MDR["Ozon"],
    },
    {
        "code": "rub-tbank",
        "currency": "RUB",
        "kind": ExpressMethod.KIND_TRANSGRAN,
        "payment_system_name": "TBank",
        "cross_border_currency": "UZS",
        "min_amount": Decimal("100"),
        "max_amount": Decimal("150000"),
        "total_fee": EXPRESS_MDR["TBank"],
    },
    {
        "code": "rub-transgran-tjs",
        "currency": "RUB",
        "kind": ExpressMethod.KIND_TRANSGRAN,
        "payment_system_name": "Ozon",
        "cross_border_currency": "TJS",
        "min_amount": Decimal("100"),
        "max_amount": Decimal("150000"),
        "total_fee": EXPRESS_MDR["Ozon"],
    },
    {
        "code": "rub-psb",
        "currency": "RUB",
        "kind": ExpressMethod.KIND_TRANSGRAN,
        "payment_system_name": "PSB",
        "cross_border_currency": "TJS",
        "min_amount": Decimal("100"),
        "max_amount": Decimal("150000"),
        "total_fee": EXPRESS_MDR["PSB"],
    },
    {
        "code": "rub-uralsib",
        "currency": "RUB",
        "kind": ExpressMethod.KIND_TRANSGRAN,
        "payment_system_name": "Uralsib",
        "cross_border_currency": "TJS",
        "min_amount": Decimal("100"),
        "max_amount": Decimal("150000"),
        "total_fee": EXPRESS_MDR["Uralsib"],
    },
    {
        "code": "rub-gazprom",
        "currency": "RUB",
        "kind": ExpressMethod.KIND_TRANSGRAN,
        "payment_system_name": "Gazprombank",
        "cross_border_currency": "TJS",
        "min_amount": Decimal("100"),
        "max_amount": Decimal("150000"),
        "total_fee": EXPRESS_MDR["Gazprombank"],
    },
    {
        "code": "kzt-c2c",
        "currency": "KZT",
        "kind": ExpressMethod.KIND_CARD,
        "payment_system_name": "C2C",
        "cross_border_currency": "",
        "min_amount": Decimal("20000"),
        "max_amount": Decimal("500000"),
        "total_fee": EXPRESS_KZT_LOCAL_MDR,
    },
    {
        "code": "kzt-c2ckzt",
        "currency": "KZT",
        "kind": ExpressMethod.KIND_TRANSGRAN,
        "payment_system_name": "C2CKZT",
        "cross_border_currency": "",
        "min_amount": Decimal("3000"),
        "max_amount": Decimal("500000"),
        "total_fee": EXPRESS_KZT_TRANSGRAN_MDR,
    },
    {
        "code": "kzt-phonekzt",
        "currency": "KZT",
        "kind": ExpressMethod.KIND_SBP,
        "payment_system_name": "PHONEKZT",
        "cross_border_currency": "",
        "min_amount": Decimal("20000"),
        "max_amount": Decimal("500000"),
        "total_fee": EXPRESS_KZT_LOCAL_MDR,
    },
)

PIPAY_PS_NAMES = ("Ozon", "TBank")
HUMAN_PS_NAMES = ("PSB", "Uralsib", "Gazprombank")
KZT_PS_NAMES = ("C2C", "C2CKZT", "PHONEKZT")
PS_FIELDS = {
    "phone": {"regex": r"^.+$", "pattern": "phone"},
    "card_number": {"regex": r"^\d{13,19}$", "pattern": "card"},
    "owner": {"regex": r"^.+$", "pattern": "holder"},
    "bank": {"regex": r"^.+$", "pattern": "bank"},
    "payment_form_url": {"regex": r"^https?://.+$", "pattern": "url"},
}


def _deposit_address(username: str) -> str:
    try:
        from basics.utils import generate_address

        address = generate_address()
        if address:
            return address
    except Exception as exc:
        print(f"  ! crypto service unavailable ({exc}); placeholder address")
    return f"express_{username}"


def _ensure_ps(currency: Currency, name: str) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=name, currency=currency).first()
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
        ps = PaymentSystem.objects.create(name=name, currency=currency, **defaults)
        print(f"  + PaymentSystem {name}")
        return ps
    ps.in_on = True
    fields = ["in_on"]
    # Uralsib and Gazprombank are shared with other merchants. Keep their fields.
    if name not in {"Uralsib", "Gazprombank"} or not ps.required_fields:
        ps.required_fields = PS_FIELDS
        fields.append("required_fields")
    ps.save(update_fields=fields)
    print(f"  ~ PaymentSystem {name}")
    return ps


def _kzt_rate(ps_name: str) -> Decimal:
    currency = Currency.objects.filter(symbol="KZT").first()
    ps = PaymentSystem.objects.filter(name=ps_name, currency=currency).first() if currency else None
    rate = getattr(ps, "usdt_exchange_rate", None) if ps is not None else None
    if rate is not None and rate > 0:
        return Decimal(rate)
    return Decimal("500")


def _ensure_kzt_ps(currency: Currency, name: str) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=name, currency=currency).first()
    if ps is None:
        rate = _kzt_rate("C2CKZT")
        fields = PS_FIELDS
        if name == "PHONEKZT":
            fields = {"phone": {"regex": r"^\+?\d{10,15}$", "pattern": "phone"}}
        elif name in {"C2C", "C2CKZT"}:
            fields = {"card_number": {"regex": r"^\d{13,19}$", "pattern": "card"}}
        ps = PaymentSystem.objects.create(
            name=name,
            currency=currency,
            usdt_exchange_rate=rate,
            expired_time_in=datetime.timedelta(minutes=15),
            arbitrage_time_in=datetime.timedelta(minutes=30),
            auto_close_amount=Decimal("-1"),
            expired_time_out=datetime.timedelta(minutes=15),
            confirm_time_out=datetime.timedelta(minutes=15),
            constrain_time_out=datetime.timedelta(hours=4),
            in_on=True,
            out_on=False,
            sbp_compatible=name == "PHONEKZT",
            required_fields=fields,
        )
        print(f"  + PaymentSystem {name} KZT")
        return ps
    if not ps.in_on:
        ps.in_on = True
        ps.save(update_fields=["in_on"])
    print(f"  ~ PaymentSystem {name} KZT")
    return ps


def _wire_solutions(merchant: Merchant) -> None:
    """Ozon/TBank → PiPay; PSB/Uralsib/Gazprombank → TJS traders; KZT → C2C/C2CKZT/PHONEKZT."""
    from payments.pipay_client import pipay_trader_username

    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    currency, _ = Currency.objects.get_or_create(symbol="RUB", defaults={"name": "Russian Ruble"})
    # Ozon / TBank / PSB / Uralsib / Gazprombank: Express min 100 RUB.
    bank_limits = {
        "min_limit_in": Decimal("100"),
        "max_limit_in": Decimal("150000"),
        "min_limit_out": Decimal("100"),
        "max_limit_out": Decimal("150000"),
    }
    for name in (*PIPAY_PS_NAMES, *HUMAN_PS_NAMES):
        ps = _ensure_ps(currency, name)
        rate = EXPRESS_MDR[name]
        limits = bank_limits
        ensure_merchant_solution(
            merchant,
            ps,
            traffic,
            overwrite_limits=True,
            overwrite_mdr=True,
            limits=limits,
            mdr_in=rate,
            mdr_out=rate,
        )
        print(f"  ~ Express MDR {name} {rate}% min_in={limits['min_limit_in']}")
    trader_name = pipay_trader_username()
    from basics.models import Trader

    if Trader.objects.filter(user__username=trader_name).exists():
        print(f"  ~ PiPay trader {trader_name} present — Ozon/TBank go through the shop")
    else:
        print(f"  ! PiPay trader {trader_name} missing — run shell_setup_pipay.py with APPLY=1")
    if Trader.objects.filter(user__username="mnotka").exists():
        print("  ~ trader mnotka present — PSB cascade is human-only")
    else:
        print("  ! trader mnotka missing — run shell_setup_mnotka_psb.py with APPLY=1")

    kzt, _ = Currency.objects.get_or_create(symbol="KZT", defaults={"name": "Kazakhstani Tenge"})
    for name in KZT_PS_NAMES:
        ps = _ensure_kzt_ps(kzt, name)
        rate, limits = KZT_SOLUTION[name]
        ensure_merchant_solution(
            merchant,
            ps,
            traffic,
            overwrite_limits=True,
            overwrite_mdr=True,
            limits=limits,
            mdr_in=rate,
            mdr_out=rate,
        )
        print(f"  ~ Express MDR {name} KZT {rate}% min_in={limits['min_limit_in']}")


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

    _wire_solutions(merchant)

    # Комиссия Express: RUB — ABCEX, KZT — Bybit Kaspi 20 000. Не торговый курс PS.
    usdt_rate = Decimal("100")
    kzt_rate = Decimal("500")
    try:
        from payments.integrations.express.services import fetch_express_kzt_rate, fetch_express_rub_rate

        live = fetch_express_rub_rate()
        if live is not None and live > 0:
            usdt_rate = live
            print(f"  ~ USDT/RUB ABCEX {usdt_rate}")
        else:
            print("  ! USDT/RUB unavailable — ExpressMethod.usdt_rate=100")
        live_kzt = fetch_express_kzt_rate()
        if live_kzt is not None and live_kzt > 0:
            kzt_rate = live_kzt
            print(f"  ~ USDT/KZT Bybit Kaspi {kzt_rate}")
        else:
            print("  ! USDT/KZT unavailable — ExpressMethod.usdt_rate=500")
    except Exception as exc:
        print(f"  ! Express rate fetch failed ({exc})")

    for row in METHODS:
        rate = kzt_rate if row["currency"] == "KZT" else usdt_rate
        method, made = ExpressMethod.objects.update_or_create(
            config=config,
            code=row["code"],
            defaults={**row, "usdt_rate": rate, "receipt_required": False, "active": True},
        )
        geo = method.cross_border_currency or "-"
        print(
            f"  {'+' if made else '~'} method {method.code} "
            f"ps={method.payment_system_name or '-'} geo={geo} fee {method.total_fee}% rate {method.usdt_rate}"
        )

    print("\nАдрес API")
    print("  https://api.avapay.net")
    print("Токен (Bearer)")
    print(f"  {config.bearer_token}")
    print("Секрет подписи")
    print(f"  {config.webhook_secret}")
    print("Отмена заявки: включена")
    print("Подпись вебхука: Заголовок SIGN")
    print(
        "Methods: rub-ozon (Ozon/UZS 13%), rub-tbank (TBank/UZS 11.5%), "
        "rub-transgran-tjs (Ozon/TJS 13%), rub-psb (PSB/TJS 9% from 100), "
        "rub-uralsib (Uralsib/TJS 9% from 100), rub-gazprom (Gazprombank/TJS 9% from 100), "
        "kzt-c2c / kzt-phonekzt (14% from 20000), kzt-c2ckzt (12% from 3000)"
    )
    print(f"Логин кабинета: {MERCHANT_USERNAME}")
    print(f"Пароль кабинета: {password}")
    return {"merchant_id": str(merchant.id), "bearer_token": config.bearer_token}


run()
