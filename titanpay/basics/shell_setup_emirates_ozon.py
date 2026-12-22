"""Мерчант emirates: добавить pay-in Ozon, ставка 10.5%, лимит 100–150000 RUB.

Другие методы emirates, пароль и API-ключи не меняются.
Первичка и вторичка создаются обе.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_setup_emirates_ozon.py

  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_setup_emirates_ozon.py
"""
from __future__ import annotations

import os
from decimal import Decimal

from django.db import transaction

from basics.models import Currency, PaymentSystem, TraderTeamRates, TrafficType
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant, MerchantSolution
from payments.models import RoutingCascade

MERCHANT_USERNAME = os.environ.get("EMIRATES_USERNAME", "emirates").strip() or "emirates"
PS_NAME = "Ozon"
MDR = Decimal(os.environ.get("EMIRATES_OZON_MDR", "10.5") or "10.5")
LIMITS = {
    "min_limit_in": Decimal(os.environ.get("EMIRATES_OZON_MIN_IN", "100") or "100"),
    "max_limit_in": Decimal(os.environ.get("EMIRATES_OZON_MAX_IN", "150000") or "150000"),
    "min_limit_out": Decimal("0"),
    "max_limit_out": Decimal("0"),
}


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def _merchant() -> Merchant:
    merchant = (
        Merchant.objects.select_related("user")
        .filter(user__username__iexact=MERCHANT_USERNAME)
        .first()
    )
    if merchant is None:
        raise SystemExit(f"ERROR: merchant {MERCHANT_USERNAME} not found")
    return merchant


def _print_current(merchant: Merchant, ps: PaymentSystem) -> None:
    print(f"  merchant {merchant.user.username}")
    sols = MerchantSolution.objects.filter(merchant=merchant, payment_system=ps).order_by("ftd", "status")
    if not sols:
        print("    Ozon: решения нет")
    for sol in sols:
        print(
            f"    Ozon ftd={int(sol.ftd)} status={sol.status} mdr_in={sol.mdr_in}% "
            f"limits {sol.min_limit_in}–{sol.max_limit_in}"
        )
    rates = TraderTeamRates.objects.filter(payment_system=ps).select_related("team").order_by("team__name")
    if not rates:
        print("    ! Ozon: no trader team rate")
    for rate in rates:
        mark = " !" if rate.mdr_in is not None and rate.mdr_in > MDR else ""
        print(f"    team {rate.team.name} {rate.mdr_in}%{mark}")
    cascade = RoutingCascade.objects.filter(payment_system=ps, merchant=merchant).first()
    if cascade is None:
        cascade = RoutingCascade.objects.filter(payment_system=ps, merchant__isnull=True).first()
        print("    cascade", "default" if cascade else "none")
    else:
        print("    cascade merchant")
    if cascade:
        for slot in cascade.slots.select_related("trader__user", "team").order_by("position"):
            name = slot.trader.user.username if slot.trader_id else f"team:{slot.team.name}"
            print(f"      slot {slot.position} {name}")


def run() -> dict:
    apply = _apply()
    currency = Currency.objects.filter(symbol="RUB").first()
    if currency is None:
        raise SystemExit("ERROR: Currency RUB not found")
    ps = PaymentSystem.objects.filter(name=PS_NAME, currency=currency).first()
    if ps is None:
        raise SystemExit("ERROR: PaymentSystem Ozon RUB not found")
    merchant = _merchant()

    print("=" * 60)
    print(f"emirates Ozon  mdr {MDR}%  limits {LIMITS['min_limit_in']}–{LIMITS['max_limit_in']}  APPLY={int(apply)}")
    print("=" * 60)
    _print_current(merchant, ps)
    if not apply:
        print("Dry run. Re-run with APPLY=1.")
        print("DONE")
        return {}

    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    with transaction.atomic():
        if not ps.in_on:
            ps.in_on = True
            ps.save(update_fields=["in_on"])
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
            min_limit_out=LIMITS["min_limit_out"],
            max_limit_out=LIMITS["max_limit_out"],
            traffic=traffic,
        )

    print("после:")
    _print_current(merchant, ps)
    print("DONE")
    return {
        "merchant": merchant.user.username,
        "mdr": str(MDR),
        "min_limit_in": str(LIMITS["min_limit_in"]),
        "max_limit_in": str(LIMITS["max_limit_in"]),
    }


if not str(__name__).startswith("basics."):
    run()
