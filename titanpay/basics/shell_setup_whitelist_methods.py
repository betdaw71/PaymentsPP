"""Мерчант whitelist: методы, ставки, лимит pay-in от 100 RUB, первичка и вторичка.

  Ozon + cross_border_currency=UZS  11.5%
  Ozon + cross_border_currency=VND   9.5%
  PSB / Uralsib / Gazprombank         8%
  TBank / Тинькофф не трогаем.

Ozon — одна платёжная система, поэтому UZS и VND пишутся в MerchantGeoMdr.
Базовая ставка решения Ozon остаётся 11.5%: без гео или для TJS берётся она.

Мерчант уже должен существовать. Пароль и API-ключи не меняются.
Другие методы мерчанта не выключаются. Верхний лимит существующего решения сохраняется.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_setup_whitelist_methods.py

  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_setup_whitelist_methods.py
"""
from __future__ import annotations

import os
from decimal import Decimal

from django.db import transaction

from basics.models import Currency, PaymentSystem, TraderTeamRates, TrafficType
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant, MerchantGeoMdr, MerchantSolution
from payments.pipay_client import TRADER_MDR, pipay_method_for, pipay_trader_username

BANK_MDR = Decimal("8")
OZON_BASE_MDR = Decimal("11.5")
OZON_GEO_MDR = {
    "UZS": Decimal("11.5"),
    "VND": Decimal("9.5"),
}
BANK_PS = ("PSB", "Uralsib", "Gazprombank")
OZON_PS = "Ozon"


def _merchant_username() -> str:
    return (os.environ.get("WHITELIST_USERNAME") or "whitelist").strip() or "whitelist"


def _min_in() -> Decimal:
    return Decimal(os.environ.get("WHITELIST_MIN_IN", "100") or "100")


def _default_max_in() -> Decimal:
    return Decimal(os.environ.get("WHITELIST_MAX_IN", "500000") or "500000")


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def _merchant() -> Merchant:
    merchant = (
        Merchant.objects.select_related("user")
        .filter(user__username__iexact=_merchant_username())
        .first()
    )
    if merchant is not None:
        return merchant
    similar = list(
        Merchant.objects.filter(user__username__icontains="whitelist").values_list(
            "user__username", flat=True
        )[:10]
    )
    hint = f" Похожие: {', '.join(similar)}." if similar else ""
    raise SystemExit(f"ERROR: merchant {_merchant_username()} not found.{hint}")


def _ps(currency: Currency, name: str) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=name, currency=currency).first()
    if ps is None:
        raise SystemExit(f"ERROR: нет PaymentSystem {name} {currency.symbol}")
    return ps


def _max_in(merchant: Merchant, ps: PaymentSystem) -> Decimal:
    current = [
        sol.max_limit_in
        for sol in MerchantSolution.objects.filter(merchant=merchant, payment_system=ps, status=1)
        if sol.max_limit_in and sol.max_limit_in >= _min_in()
    ]
    if current:
        return max(current)
    return _default_max_in()


def _print_current(merchant: Merchant, systems: list[PaymentSystem]) -> None:
    print("сейчас:")
    for ps in systems:
        sols = MerchantSolution.objects.filter(merchant=merchant, payment_system=ps).order_by("ftd", "status")
        if not sols:
            print(f"  {ps.name}: решений нет")
        for sol in sols:
            print(
                f"  {ps.name} ftd={int(sol.ftd)} status={sol.status} "
                f"mdr_in={sol.mdr_in} limits={sol.min_limit_in}–{sol.max_limit_in}"
            )
        for row in MerchantGeoMdr.objects.filter(merchant=merchant, payment_system=ps).order_by(
            "cross_border_currency"
        ):
            print(f"  {ps.name} geo {row.cross_border_currency} mdr_in={row.mdr_in}")


def _warn_rates(systems: dict[str, PaymentSystem]) -> None:
    shop = TRADER_MDR.get("Ozon")
    if shop is not None and OZON_GEO_MDR["VND"] < shop:
        print(
            f"WARN: Ozon VND {OZON_GEO_MDR['VND']}% ниже ставки шопа PiPay {shop}%. "
            "Фильтр маржи может не выдать реквизит на Вьетнам."
        )
    if shop is not None and OZON_GEO_MDR["UZS"] < shop:
        print(f"WARN: Ozon UZS {OZON_GEO_MDR['UZS']}% ниже ставки шопа PiPay {shop}%.")
    trader = pipay_trader_username()
    from django.contrib.auth.models import User

    if User.objects.filter(username__iexact=trader).exists():
        print(f"PiPay trader {trader}: есть")
    else:
        print(f"WARN: PiPay trader {trader} не найден — Ozon некуда маршрутизировать")
    for geo in OZON_GEO_MDR:
        picked = pipay_method_for("Ozon", geo)
        print(f"  Ozon {geo} -> PiPay {picked[0] if picked else 'нет метода'}")
    for name in BANK_PS:
        ps = systems[name]
        rates = TraderTeamRates.objects.filter(payment_system=ps).select_related("team")
        if not rates:
            print(f"WARN: нет TraderTeamRates для {name}")
            continue
        teams = ", ".join(f"{row.team.name}:{row.mdr_in}" for row in rates[:8])
        print(f"  {name} team rates: {teams}")


def _limits(max_in: Decimal) -> dict:
    return {
        "min_limit_in": _min_in(),
        "max_limit_in": max_in,
        "min_limit_out": Decimal("0"),
        "max_limit_out": Decimal("0"),
    }


def _set_solution(merchant, ps, traffic, mdr: Decimal, max_in: Decimal) -> None:
    merchant.payment_systems.add(ps)
    ensure_merchant_solution(
        merchant,
        ps,
        traffic,
        overwrite_limits=False,
        overwrite_mdr=False,
        limits=_limits(max_in),
        mdr_in=mdr,
        mdr_out=mdr,
    )
    MerchantSolution.objects.filter(merchant=merchant, payment_system=ps, status=1).update(
        mdr_in=mdr,
        min_limit_in=_min_in(),
        max_limit_in=max_in,
    )


def run() -> dict:
    apply = _apply()
    currency = Currency.objects.filter(symbol="RUB").first()
    if currency is None:
        raise SystemExit("ERROR: Currency RUB not found")
    merchant = _merchant()
    systems = {name: _ps(currency, name) for name in (*BANK_PS, OZON_PS)}
    print("=" * 60)
    print(f"whitelist methods  merchant={merchant.user.username}  APPLY={int(apply)}")
    print(f"min in {_min_in()} RUB  ftd=0 вторичка, ftd=1 первичка")
    print("TBank / Тинькофф: не меняем")
    print("=" * 60)
    _print_current(merchant, list(systems.values()))
    _warn_rates(systems)
    print("будет:")
    for name in BANK_PS:
        print(f"  {name} {BANK_MDR}%  min {_min_in()}  max {_max_in(merchant, systems[name])}")
    print(
        f"  Ozon solution {OZON_BASE_MDR}%  min {_min_in()}  "
        f"max {_max_in(merchant, systems[OZON_PS])}"
    )
    for geo, mdr in OZON_GEO_MDR.items():
        print(f"  Ozon {geo} {mdr}%")

    if not apply:
        print("Dry run. Re-run with APPLY=1.")
        print("DONE")
        return {}

    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    with transaction.atomic():
        for name in BANK_PS:
            ps = systems[name]
            _set_solution(merchant, ps, traffic, BANK_MDR, _max_in(merchant, ps))
        ozon = systems[OZON_PS]
        _set_solution(merchant, ozon, traffic, OZON_BASE_MDR, _max_in(merchant, ozon))
        for geo, mdr in OZON_GEO_MDR.items():
            row, created = MerchantGeoMdr.objects.update_or_create(
                merchant=merchant,
                payment_system=ozon,
                cross_border_currency=geo,
                defaults={"mdr_in": mdr},
            )
            print(f"  {'+' if created else '~'} MerchantGeoMdr Ozon {geo} {row.mdr_in}%")

    print("после:")
    _print_current(merchant, list(systems.values()))
    print("DONE")
    return {"merchant": merchant.user.username}


if not str(__name__).startswith("basics."):
    run()
