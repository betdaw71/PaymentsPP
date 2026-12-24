"""Добавить SberObmen методы PSB, Uralsib, Gazprombank.

Скрипт только создаёт отсутствующие решения по банкам.
Пароль, API token, private key и уже существующие решения не меняет.
Если кабинета, токена или ключа нет, скрипт останавливается и ничего не создаёт.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_add_sberobmen_banks.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_add_sberobmen_banks.py
"""
from __future__ import annotations

import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction
from rest_framework.authtoken.models import Token

from basics.models import Currency, PaymentSystem, TrafficType
from merchant.models import Merchant, MerchantSolution
from payments.models import APIKeys

MERCHANT_USERNAME = os.environ.get("SBEROBMEN_USERNAME", "SberObmen").strip() or "SberObmen"
BANK_PS_NAMES = ("PSB", "Uralsib", "Gazprombank")
BANK_MDR = Decimal("7.5")
LIMITS = {
    "min_limit_in": Decimal("100"),
    "max_limit_in": Decimal("150000"),
    "min_limit_out": Decimal("100"),
    "max_limit_out": Decimal("150000"),
}


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def _snapshot(user: User, merchant: Merchant) -> dict:
    token = Token.objects.filter(user=user).first()
    keys = list(APIKeys.objects.filter(merchant=merchant).order_by("created_at"))
    return {
        "password": user.password,
        "token": token.key if token else None,
        "token_count": Token.objects.filter(user=user).count(),
        "keys": [(str(item.id), str(item.private_key), item.active) for item in keys],
    }


def _assert_unchanged(before: dict, after: dict) -> None:
    if before != after:
        raise SystemExit("ERROR: credentials changed, transaction rolled back")


def run() -> None:
    apply = _apply()
    print("=" * 60)
    print(f"SberObmen banks only  APPLY={int(apply)}")
    print("password, token and private key are not changed")
    print("=" * 60)

    user = User.objects.filter(username__iexact=MERCHANT_USERNAME).select_related("merchant").first()
    if user is None or not hasattr(user, "merchant"):
        raise SystemExit("ERROR: merchant SberObmen not found, nothing created")
    merchant = user.merchant
    before = _snapshot(user, merchant)
    if not before["token"] or not any(active for _id, _key, active in before["keys"]):
        raise SystemExit("ERROR: token or private key missing, nothing created")

    currency = Currency.objects.filter(symbol="RUB").first()
    if currency is None:
        raise SystemExit("ERROR: Currency RUB not found")
    systems = []
    for name in BANK_PS_NAMES:
        ps = PaymentSystem.objects.filter(name=name, currency=currency).first()
        if ps is None:
            raise SystemExit(f"ERROR: PaymentSystem {name} RUB not found")
        systems.append(ps)

    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    print(f"  login {user.username}")
    print(f"  token {before['token']}")
    active_key = next(key for _id, key, active in before["keys"] if active)
    print(f"  private key {active_key}")

    for ps in systems:
        for ftd in (False, True):
            exists = MerchantSolution.objects.filter(
                merchant=merchant, payment_system=ps, ftd=ftd, status=1
            ).exists()
            print(f"  {'keep' if exists else 'add'} {ps.name} ftd={int(ftd)}")

    if not apply:
        print("Dry run. Re-run with APPLY=1.")
        return

    with transaction.atomic():
        for ps in systems:
            merchant.payment_systems.add(ps)
            for ftd in (False, True):
                exists = MerchantSolution.objects.filter(
                    merchant=merchant, payment_system=ps, ftd=ftd, status=1
                ).exists()
                if exists:
                    print(f"  = {ps.name} ftd={int(ftd)} left as is")
                    continue
                MerchantSolution.objects.create(
                    merchant=merchant,
                    payment_system=ps,
                    ftd=ftd,
                    status=1,
                    traffic=traffic,
                    mdr_in=BANK_MDR,
                    mdr_out=BANK_MDR,
                    autoclose_arbitrage=False,
                    **LIMITS,
                )
                print(f"  + {ps.name} ftd={int(ftd)} {BANK_MDR}% min {LIMITS['min_limit_in']}")
        user.refresh_from_db()
        _assert_unchanged(before, _snapshot(user, merchant))

    print("Done. Credentials unchanged.")
    print(f"  token {before['token']}")
    print(f"  private key {active_key}")


if __name__ in {"__main__", "django.core.management.commands.shell"}:
    run()
