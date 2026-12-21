"""Мерчант emirates: PSB, Uralsib, Gazprombank. Ставка 7.5%.

Лимиты pay-in по умолчанию 1000–500000 RUB, как у brabus / payscrow / Onyxpay.
Другие лимиты: EMIRATES_MIN_IN и EMIRATES_MAX_IN.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_setup_emirates.py

  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_setup_emirates.py

Пароль нового кабинета: EMIRATES_PASSWORD, иначе скрипт генерирует его и печатает один раз.
Повторный запуск не меняет пароль и не перевыпускает ключи. Ставку 7.5% выставляет снова.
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
from merchant.models import Merchant, MerchantSolution
from payments.models import APIKeys
from trade.models import Address

MERCHANT_USERNAME = os.environ.get("EMIRATES_USERNAME", "emirates").strip() or "emirates"
MDR = Decimal(os.environ.get("EMIRATES_MDR", "7.5") or "7.5")
PS_NAMES = ("PSB", "Uralsib", "Gazprombank")
LIMITS = {
    "min_limit_in": Decimal(os.environ.get("EMIRATES_MIN_IN", "1000")),
    "max_limit_in": Decimal(os.environ.get("EMIRATES_MAX_IN", "500000")),
    "min_limit_out": Decimal("0"),
    "max_limit_out": Decimal("0"),
}
PS_FIELDS = {
    "phone": {"regex": r"^.+$", "pattern": "phone"},
    "card_number": {"regex": r"^\d{13,19}$", "pattern": "card"},
    "bank_name": {"regex": r"^.+$", "pattern": "bank"},
}


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def _generate_password(length: int = 16) -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c.islower() for c in password) and any(c.isupper() for c in password) and any(c.isdigit() for c in password):
            return password


def _password() -> str:
    password = (os.environ.get("EMIRATES_PASSWORD") or "").strip() or _generate_password()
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
            print(f"  ! crypto address longer than 42 chars; placeholder address")
    except Exception as exc:
        print(f"  ! crypto service unavailable ({exc}); placeholder address")
    return f"em_{username}_{uuid.uuid4().hex[:16]}"[:42]


def _ensure_ps(currency: Currency, name: str) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=name, currency=currency).first()
    if ps is None:
        raise SystemExit(f"ERROR: PaymentSystem {name} RUB not found")
    changed = []
    if not ps.in_on:
        ps.in_on = True
        changed.append("in_on")
    if not ps.required_fields:
        ps.required_fields = PS_FIELDS
        changed.append("required_fields")
    if changed:
        ps.save(update_fields=changed)
    print(f"  ~ PaymentSystem {name} in_on={int(ps.in_on)}")
    return ps


def _print_trader_rates(systems: list[PaymentSystem]) -> None:
    print("  trader rates:")
    for ps in systems:
        rates = (
            TraderTeamRates.objects.filter(payment_system=ps)
            .select_related("team")
            .order_by("team__name")
        )
        if not rates:
            print(f"    ! {ps.name}: no trader team rate")
            continue
        for rate in rates:
            mark = " !" if rate.mdr_in is not None and rate.mdr_in > MDR else ""
            print(f"    {rate.team.name} {ps.name} {rate.mdr_in}%{mark}")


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
    for ps_name in PS_NAMES:
        sols = MerchantSolution.objects.filter(
            merchant=merchant,
            payment_system__name=ps_name,
            status=1,
        ).select_related("payment_system")
        if not sols:
            print(f"    {ps_name}: решения нет")
            continue
        for sol in sols:
            print(
                f"    {ps_name} ftd={int(sol.ftd)} mdr_in={sol.mdr_in}% "
                f"limits {sol.min_limit_in}–{sol.max_limit_in}"
            )


def run(password: str | None = None) -> dict:
    apply = _apply()
    print("=" * 60)
    print(f"emirates  PSB / Uralsib / Gazprombank  mdr {MDR}%  APPLY={int(apply)}")
    print(f"limits in {LIMITS['min_limit_in']}–{LIMITS['max_limit_in']}")
    print("=" * 60)

    currency = Currency.objects.filter(symbol="RUB").first()
    if currency is None:
        raise SystemExit("ERROR: Currency RUB not found")
    missing = [
        name
        for name in PS_NAMES
        if not PaymentSystem.objects.filter(name=name, currency=currency).exists()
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
        systems = [_ensure_ps(currency, name) for name in PS_NAMES]
        email = f"{MERCHANT_USERNAME}@merchant.local"
        user = User.objects.filter(username__iexact=MERCHANT_USERNAME).first()
        if user is None:
            user = User.objects.create(username=MERCHANT_USERNAME, email=email, first_name="emirates")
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
    print("ГОТОВО — emirates")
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
    print("  payment_system:        PSB | Uralsib | Gazprombank")
    print("  currency:              RUB")
    print(f"  MDR:                   {MDR}%")
    print(f"  limits in:             {LIMITS['min_limit_in']}–{LIMITS['max_limit_in']}")
    print("  POST https://api.avapay.net/api/v1/payments/in/")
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
