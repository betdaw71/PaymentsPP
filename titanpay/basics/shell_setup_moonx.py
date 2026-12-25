"""Мерчант moonx: PSB, Uralsib, Gazprombank. Ставка 6.5%, pay-in 100000–150000 RUB.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_moonx.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_moonx.py

Пароль нового кабинета: MOONX_PASSWORD, иначе Moonx_6k5_2026!
Повторный запуск не меняет пароль и не перевыпускает ключи.
"""
from __future__ import annotations

import os
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction
from rest_framework.authtoken.models import Token

from basics.models import Balance, Currency, Language, PaymentSystem, TraderTeamRates, TrafficType
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant, MerchantSolution
from payments.models import APIKeys
from trade.models import Address

MERCHANT_USERNAME = os.environ.get("MOONX_USERNAME", "moonx").strip() or "moonx"
DEFAULT_PASSWORD = os.environ.get("MOONX_PASSWORD", "Moonx_6k5_2026!")
MDR = Decimal(os.environ.get("MOONX_MDR", "6.5") or "6.5")
PS_NAMES = ("PSB", "Uralsib", "Gazprombank")
LIMITS = {
    "min_limit_in": Decimal(os.environ.get("MOONX_MIN_IN", "100000")),
    "max_limit_in": Decimal(os.environ.get("MOONX_MAX_IN", "150000")),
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


def _deposit_address(username: str) -> str:
    try:
        from basics.utils import generate_address

        address = generate_address()
        if address:
            return address
    except Exception as exc:
        print(f"  ! crypto service unavailable ({exc}); placeholder address")
    return f"moonx_{username}_{uuid.uuid4().hex[:16]}"


def _ensure_ps(currency: Currency, name: str) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=name, currency=currency).first()
    if ps is None:
        raise SystemExit(f"PaymentSystem {name} RUB not found")
    if not ps.in_on:
        ps.in_on = True
        ps.save(update_fields=["in_on"])
    if not ps.required_fields:
        ps.required_fields = PS_FIELDS
        ps.save(update_fields=["required_fields"])
    print(f"  ~ PaymentSystem {name}")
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
            mark = " !" if rate.mdr_in > MDR else ""
            print(f"    {rate.team.name} {ps.name} {rate.mdr_in}%{mark}")


def run(password: str = DEFAULT_PASSWORD) -> dict:
    apply = _apply()
    print("=" * 60)
    print(f"moonx  PSB / Uralsib / Gazprombank  mdr {MDR}%  APPLY={int(apply)}")
    print(f"limits in {LIMITS['min_limit_in']}–{LIMITS['max_limit_in']}")
    print("=" * 60)
    if not apply:
        print("Dry run. Re-run with APPLY=1.")
        return {}

    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    currency = Currency.objects.filter(symbol="RUB").first()
    if currency is None:
        raise SystemExit("Currency RUB not found")

    password_set = False
    with transaction.atomic():
        systems = [_ensure_ps(currency, name) for name in PS_NAMES]
        email = f"{MERCHANT_USERNAME}@merchant.local"
        user, user_created = User.objects.get_or_create(
            username=MERCHANT_USERNAME,
            defaults={"email": email, "first_name": "moonx"},
        )
        if user_created:
            user.set_password(password)
            user.save()
            password_set = True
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
                telegram="@moonx",
                phone="+79000000240",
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
        else:
            token, _ = Token.objects.get_or_create(user=user)

    print("\n" + "=" * 60)
    print("ГОТОВО — moonx")
    print("=" * 60)
    print("  cabinet:               https://avapay.cc/")
    print(f"  login:                 {MERCHANT_USERNAME}")
    if password_set:
        print(f"  password:              {password}")
    else:
        print("  password:              unchanged (merchant already existed)")
    print(f"  API token:             {token.key}")
    print(f"  private key:           {api_key.private_key}")
    print("  Authorization:         Token <api token>")
    print("  Signature:             SHA256(sorted JSON body + private key)")
    print("  payment_system:        PSB | Uralsib | Gazprombank")
    print("  currency:              RUB")
    print(f"  MDR:                   {MDR}%")
    print(f"  limits in:             {LIMITS['min_limit_in']}–{LIMITS['max_limit_in']}")
    print("  POST https://api.avapay.net/api/v1/payments/in/")
    _print_trader_rates(systems)
    return {
        "merchant_id": str(merchant.id),
        "token": token.key,
        "private_key": str(api_key.private_key),
        "password": password if password_set else "",
        "mdr": str(MDR),
    }


run()
