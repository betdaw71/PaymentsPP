"""Мерчант payadmit: локальный KZT, трансгран KZT и локальный KGS.

Методы:
  KZT  C2C       локальная карта
  KZT  PHONEKZT  локальный телефон
  KZT  C2CKZT    трансгран
  KGS  QRKGS     QR
  KGS  C2CKGS    карта
  KGS  PHONEKGS  телефон

Ставка pay-in по умолчанию 8.5% — как у локальных KZT-мерчантов и не ниже
ставки Patriot local. Другая ставка: PAYADMIT_MDR.
Лимиты по умолчанию:
  локальный KZT  1000–1000000
  трансгран KZT  4000–500000
  KGS            100–500000
Выплаты выключены: лимиты out = 0.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_setup_payadmit.py

  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_setup_payadmit.py

Пароль нового кабинета: PAYADMIT_PASSWORD, иначе скрипт генерирует его и печатает один раз.
Повторный запуск не меняет пароль и не перевыпускает ключи. Ставку и лимиты выставляет снова.
"""
from __future__ import annotations

import os
import secrets
import string
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from rest_framework.authtoken.models import Token

from basics.models import Balance, Currency, Language, PaymentSystem, TraderTeamRates, TrafficType
from basics.shell_merchant_solution import ensure_merchant_solution
from basics.utils import xe_kzt_markup_for_merchant
from merchant.models import Merchant, MerchantSolution
from payments.models import APIKeys
from trade.models import Address

MERCHANT_USERNAME = os.environ.get("PAYADMIT_USERNAME", "payadmit").strip() or "payadmit"
MDR = Decimal(os.environ.get("PAYADMIT_MDR", "8.5") or "8.5")

KZT_LOCAL_LIMITS = {
    "min_limit_in": Decimal(os.environ.get("PAYADMIT_KZT_LOCAL_MIN_IN", "1000")),
    "max_limit_in": Decimal(os.environ.get("PAYADMIT_KZT_LOCAL_MAX_IN", "1000000")),
    "min_limit_out": Decimal("0"),
    "max_limit_out": Decimal("0"),
}
KZT_TRANSGRAN_LIMITS = {
    "min_limit_in": Decimal(os.environ.get("PAYADMIT_KZT_TRANSGRAN_MIN_IN", "4000")),
    "max_limit_in": Decimal(os.environ.get("PAYADMIT_KZT_TRANSGRAN_MAX_IN", "500000")),
    "min_limit_out": Decimal("0"),
    "max_limit_out": Decimal("0"),
}
KGS_LIMITS = {
    "min_limit_in": Decimal(os.environ.get("PAYADMIT_KGS_MIN_IN", "100")),
    "max_limit_in": Decimal(os.environ.get("PAYADMIT_KGS_MAX_IN", "500000")),
    "min_limit_out": Decimal("0"),
    "max_limit_out": Decimal("0"),
}

# currency, payment system, limits
METHODS = (
    ("KZT", "C2C", KZT_LOCAL_LIMITS),
    ("KZT", "PHONEKZT", KZT_LOCAL_LIMITS),
    ("KZT", "C2CKZT", KZT_TRANSGRAN_LIMITS),
    ("KGS", "QRKGS", KGS_LIMITS),
    ("KGS", "C2CKGS", KGS_LIMITS),
    ("KGS", "PHONEKGS", KGS_LIMITS),
)


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def _generate_password(length: int = 16) -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c.islower() for c in password) and any(c.isupper() for c in password) and any(c.isdigit() for c in password):
            return password


def _password() -> str:
    password = (os.environ.get("PAYADMIT_PASSWORD") or "").strip() or _generate_password()
    try:
        validate_password(password)
    except ValidationError as exc:
        raise SystemExit("ERROR: пароль не проходит проверку: " + "; ".join(exc.messages))
    return password


def _deposit_address(username: str) -> str:
    try:
        from basics.utils import generate_address

        address = generate_address()
        if address and len(address) <= 42:
            return address
        if address:
            print("  ! crypto address longer than 42 chars; placeholder address")
    except Exception as exc:
        print(f"  ! crypto service unavailable ({exc}); placeholder address")
    return f"pa_{username}_{uuid.uuid4().hex[:16]}"[:42]


def _currency(symbol: str) -> Currency:
    currency = Currency.objects.filter(symbol=symbol).first()
    if currency is None:
        raise SystemExit(f"ERROR: Currency {symbol} not found")
    return currency


def _ensure_ps(currency: Currency, name: str) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=name, currency=currency).first()
    if ps is None:
        raise SystemExit(f"ERROR: PaymentSystem {name} {currency.symbol} not found")
    if not ps.in_on:
        ps.in_on = True
        ps.save(update_fields=["in_on"])
    print(f"  ~ PaymentSystem {name} {currency.symbol} in_on={int(ps.in_on)} rate={ps.usdt_exchange_rate}")
    return ps


def _limits_for(ps: PaymentSystem) -> dict:
    symbol = ps.currency.symbol if ps.currency_id else ""
    for currency, name, limits in METHODS:
        if name == ps.name and currency == symbol:
            return limits
    raise SystemExit(f"ERROR: no limits for {ps.name} {symbol}")


def _print_trader_rates(systems: list[PaymentSystem]) -> None:
    print("  trader rates:")
    for ps in systems:
        symbol = ps.currency.symbol if ps.currency_id else "?"
        rates = (
            TraderTeamRates.objects.filter(payment_system=ps)
            .select_related("team")
            .order_by("team__name")
        )
        if not rates:
            print(f"    ! {ps.name} {symbol}: no trader team rate")
            continue
        for rate in rates:
            mark = " !" if rate.mdr_in is not None and rate.mdr_in > MDR else ""
            print(f"    {rate.team.name} {ps.name} {symbol} {rate.mdr_in}%{mark}")


def _print_existing() -> None:
    user = User.objects.filter(username__iexact=MERCHANT_USERNAME).select_related("merchant").first()
    if user is None:
        print(f"  user {MERCHANT_USERNAME}: нет, будет создан")
        return
    print(f"  user {user.username}: уже есть")
    merchant = Merchant.objects.filter(user=user).first()
    if merchant is None:
        print("  merchant: нет, будет создан")
        return
    print(f"  merchant {merchant.id}")
    for currency, ps_name, _limits in METHODS:
        sols = MerchantSolution.objects.filter(
            merchant=merchant,
            payment_system__name=ps_name,
            payment_system__currency__symbol=currency,
            status=1,
        ).select_related("payment_system")
        if not sols:
            print(f"    {ps_name} {currency}: решения нет")
            continue
        for sol in sols:
            print(
                f"    {ps_name} {currency} ftd={int(sol.ftd)} mdr_in={sol.mdr_in}% "
                f"limits {sol.min_limit_in}–{sol.max_limit_in}"
            )


def run(password: str | None = None) -> dict:
    apply = _apply()
    print("=" * 60)
    print(f"payadmit  KZT C2C/PHONEKZT/C2CKZT + KGS QR/card/phone  mdr {MDR}%  APPLY={int(apply)}")
    print(
        "limits "
        f"KZT local {KZT_LOCAL_LIMITS['min_limit_in']}–{KZT_LOCAL_LIMITS['max_limit_in']}, "
        f"KZT transgran {KZT_TRANSGRAN_LIMITS['min_limit_in']}–{KZT_TRANSGRAN_LIMITS['max_limit_in']}, "
        f"KGS {KGS_LIMITS['min_limit_in']}–{KGS_LIMITS['max_limit_in']}"
    )
    print("=" * 60)

    currencies = {symbol: _currency(symbol) for symbol in ("KZT", "KGS")}
    missing = [
        f"{name} {currency}"
        for currency, name, _limits in METHODS
        if not PaymentSystem.objects.filter(name=name, currency=currencies[currency]).exists()
    ]
    if missing:
        raise SystemExit("ERROR: нет PaymentSystem " + ", ".join(missing))

    _print_existing()
    if not apply:
        print("Dry run. Re-run with APPLY=1.")
        print("DONE")
        return {}

    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    new_password = password or _password()
    password_set = False

    with transaction.atomic():
        systems = [_ensure_ps(currencies[currency], name) for currency, name, _limits in METHODS]
        email = f"{MERCHANT_USERNAME}@merchant.local"
        user = User.objects.filter(username__iexact=MERCHANT_USERNAME).first()
        if user is None:
            user = User.objects.create(username=MERCHANT_USERNAME, email=email, first_name="payadmit")
            user.set_password(new_password)
            user.is_active = True
            user.save()
            password_set = True
            print(f"  + User {MERCHANT_USERNAME}")
        else:
            if not user.is_active:
                user.is_active = True
                user.save(update_fields=["is_active"])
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
            )
            Address.objects.create(balance=balance, address_public=_deposit_address(MERCHANT_USERNAME))
            print(f"  + Merchant {merchant.id}")

        for ps in systems:
            limits = _limits_for(ps)
            merchant.payment_systems.add(ps)
            ensure_merchant_solution(
                merchant,
                ps,
                traffic,
                overwrite_limits=True,
                overwrite_mdr=True,
                limits=limits,
                mdr_in=MDR,
                mdr_out=MDR,
            )
            MerchantSolution.objects.filter(merchant=merchant, payment_system=ps, status=1).update(
                mdr_in=MDR,
                mdr_out=MDR,
                min_limit_in=limits["min_limit_in"],
                max_limit_in=limits["max_limit_in"],
                min_limit_out=limits["min_limit_out"],
                max_limit_out=limits["max_limit_out"],
            )

        api_key = merchant.api_keys.filter(active=True).order_by("-created_at").first()
        if api_key is None:
            api_key = APIKeys.create(merchant=merchant)
            Token.objects.filter(user=user).delete()
            token = Token.objects.create(user=user)
            print("  + API key and token")
        else:
            token, created = Token.objects.get_or_create(user=user)
            print("  ~ API key kept" + (" ; token created" if created else ""))

    print("\n" + "=" * 60)
    print("ГОТОВО — payadmit")
    print("=" * 60)
    print("  cabinet:               https://avapay.cc/")
    print(f"  login:                 {user.username}")
    if password_set:
        print(f"  password:              {new_password}")
    else:
        print("  password:              unchanged (merchant already existed)")
    print(f"  API token:             {token.key}")
    print(f"  private key:           {api_key.private_key}")
    print(f"  merchant id:           {merchant.id}")
    print("  Authorization:         Token <api token>")
    print("  Signature:             SHA256(sorted JSON body + private key)")
    print("  payment_system:        C2C | PHONEKZT | C2CKZT | QRKGS | C2CKGS | PHONEKGS")
    print("  currency:              KZT for C2C, PHONEKZT, C2CKZT; KGS for QRKGS, C2CKGS, PHONEKGS")
    print(f"  MDR:                   {MDR}%")
    print(
        "  limits in:             "
        f"KZT local {KZT_LOCAL_LIMITS['min_limit_in']}–{KZT_LOCAL_LIMITS['max_limit_in']}, "
        f"KZT transgran {KZT_TRANSGRAN_LIMITS['min_limit_in']}–{KZT_TRANSGRAN_LIMITS['max_limit_in']}, "
        f"KGS {KGS_LIMITS['min_limit_in']}–{KGS_LIMITS['max_limit_in']}"
    )
    print("  payout:                off")
    for ps_name in ("C2C", "PHONEKZT", "C2CKZT"):
        print(f"  XE markup {ps_name}:        {xe_kzt_markup_for_merchant(user.username, ps_name)}")
    print("  POST https://api.avapay.net/api/v1/payments/in/h2h/")
    print("  POST https://api.avapay.net/api/v1/payments/in/invoice/")
    _print_trader_rates(systems)
    print("DONE")
    return {
        "merchant_id": str(merchant.id),
        "token": token.key,
        "private_key": str(api_key.private_key),
        "password": new_password if password_set else "",
        "mdr": str(MDR),
        "username": user.username,
    }


if not str(__name__).startswith("basics."):
    run()
