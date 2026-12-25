"""Трейдер mnotka: pay-in Ozon с трансграном, ставка 9%.

Ставит ставку команды mnotka на Ozon и включает группу с трансграном.
Гео по умолчанию TJS: заявка Ozon без cross_border_currency берёт таджикский реквизит.
Живые карту или телефон скрипт не создаёт — их добавляет трейдер в кабинете.
Пароль, кошелёк и ставки PSB не меняются. Чужие слоты каскада Ozon остаются,
mnotka добавляется в конец сохранённого каскада.

Другое гео: MNOTKA_OZON_GEO=UZS|VND|BRL и банк этого гео в MNOTKA_OZON_BANK.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_setup_mnotka_ozon.py

  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_setup_mnotka_ozon.py
"""
from __future__ import annotations

import os
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from basics.models import (
    Currency,
    PaymentDetails,
    PaymentDetailsGroup,
    PaymentSystem,
    Trader,
    TraderTeamRates,
    TrafficType,
)
from merchant.models import MerchantSolution
from payments.models import RoutingCascade, RoutingCascadeSlot
from trade.routing.transgran_requisite import GEO_OPTIONS, banks_for_geo, normalize_geo

TRADER_USERNAME = os.environ.get("MNOTKA_USERNAME", "mnotka").strip() or "mnotka"
PS_NAME = "Ozon"
MDR = Decimal(os.environ.get("MNOTKA_OZON_MDR", "9") or "9")
GEO = normalize_geo(os.environ.get("MNOTKA_OZON_GEO", "TJS") or "TJS")
BANK = (os.environ.get("MNOTKA_OZON_BANK", "Vasl Bank") or "Vasl Bank").strip()
GROUP_OWNER = "mnotka Ozon"


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def _trader() -> Trader:
    trader = (
        Trader.objects.select_related("user", "team")
        .filter(user__username__iexact=TRADER_USERNAME)
        .first()
    )
    if trader is None or trader.team_id is None:
        raise SystemExit(f"ERROR: trader {TRADER_USERNAME} not found")
    return trader


def _validate_geo() -> None:
    if GEO not in GEO_OPTIONS:
        raise SystemExit(f"ERROR: geo {GEO} is not one of {', '.join(GEO_OPTIONS)}")
    allowed = banks_for_geo(GEO)
    if BANK not in allowed:
        raise SystemExit(f"ERROR: bank {BANK} is not valid for {GEO}")


def _print_current(trader: Trader, ps: PaymentSystem) -> None:
    rate = TraderTeamRates.objects.filter(team=trader.team, payment_system=ps).first()
    if rate is None:
        print(f"  rate Ozon: none")
    else:
        print(f"  rate Ozon: {rate.mdr_in}%")
    groups = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps).order_by("owner")
    if not groups:
        print("  groups: none")
    for group in groups:
        live = PaymentDetails.objects.filter(group=group, status=1).count()
        print(
            f"  group {group.owner} status={group.status} transgran={int(group.transgran)} "
            f"geo={group.transgran_geo or '-'} bank={group.bank_name or '-'} details={live}"
        )
    others = (
        TraderTeamRates.objects.filter(payment_system=ps)
        .exclude(team=trader.team)
        .select_related("team")
        .order_by("team__name")
    )
    for row in others:
        print(f"  other team {row.team.name} {row.mdr_in}%")
    solutions = (
        MerchantSolution.objects.filter(payment_system=ps, status=1)
        .select_related("merchant__user")
        .order_by("merchant__user__username", "ftd")
    )
    if not solutions:
        print("  merchant Ozon solutions: none")
    for sol in solutions:
        mark = " !" if sol.mdr_in is not None and sol.mdr_in < MDR else ""
        print(
            f"  merchant {sol.merchant.user.username} ftd={int(sol.ftd)} "
            f"mdr={sol.mdr_in}% limits {sol.min_limit_in}–{sol.max_limit_in}{mark}"
        )
    cascades = RoutingCascade.objects.filter(payment_system=ps).select_related("merchant__user")
    if not cascades:
        print("  cascade: not saved, routing uses every team with a rate")
    for cascade in cascades:
        scope = "default" if cascade.merchant_id is None else cascade.merchant.user.username
        names = []
        for slot in cascade.slots.select_related("trader__user", "team").order_by("position"):
            if slot.trader_id and slot.trader and slot.trader.user_id:
                names.append(slot.trader.user.username)
            elif slot.team_id:
                names.append(f"team:{slot.team.name}")
        print(f"  cascade {scope}: {', '.join(names) or 'empty'}")


def _ensure_rate(trader: Trader, ps: PaymentSystem) -> None:
    rate, created = TraderTeamRates.objects.get_or_create(
        team=trader.team,
        payment_system=ps,
        defaults={"mdr_in": MDR, "mdr_out": MDR},
    )
    rate.mdr_in = MDR
    rate.mdr_out = MDR
    rate.save(update_fields=["mdr_in", "mdr_out"])
    print(f"  {'+' if created else '~'} rate Ozon {MDR}%")


def _ensure_group(trader: Trader, currency: Currency, ps: PaymentSystem, traffic: TrafficType) -> PaymentDetailsGroup:
    group = PaymentDetailsGroup.objects.filter(
        trader=trader,
        payment_system=ps,
        currency=currency,
        owner=GROUP_OWNER,
    ).first()
    fields = dict(
        owner=GROUP_OWNER,
        status=1,
        amount=Decimal("999999999"),
        in_active=True,
        out_active=False,
        min_amount_in=Decimal("0"),
        max_amount_in=Decimal("999999999"),
        min_amount_out=Decimal("0"),
        max_amount_out=Decimal("0"),
        work_type="by_card",
        deposit_number_on=False,
        amount_diff=Decimal("0"),
        deal_interval_sec=0,
        limit_per_period=Decimal("999999999"),
        current_volume=Decimal("0"),
        auto_live=timezone.now(),
        transgran=True,
        transgran_geo=GEO,
        bank_name=BANK,
    )
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            trader=trader,
            currency=currency,
            payment_system=ps,
            **fields,
        )
        print(f"  + group {GROUP_OWNER} {GEO} {BANK}")
    else:
        for key, value in fields.items():
            setattr(group, key, value)
        group.save()
        print(f"  ~ group {GROUP_OWNER} {GEO} {BANK}")
    if not group.allowed_traffic.filter(pk=traffic.pk).exists():
        group.allowed_traffic.add(traffic)
    return group


def _append_cascade(ps: PaymentSystem, trader: Trader) -> None:
    cascades = list(RoutingCascade.objects.filter(payment_system=ps).select_related("merchant__user"))
    if not cascades:
        print("  cascade Ozon: not saved")
        return
    for cascade in cascades:
        scope = "default" if cascade.merchant_id is None else cascade.merchant.user.username
        if cascade.slots.filter(trader=trader).exists() or cascade.slots.filter(team=trader.team).exists():
            print(f"  cascade {scope}: {TRADER_USERNAME} already listed")
            continue
        last = cascade.slots.order_by("-position").first()
        position = 0 if last is None else last.position + 1
        RoutingCascadeSlot.objects.create(cascade=cascade, trader=trader, position=position)
        print(f"  + cascade {scope}: {TRADER_USERNAME} at {position}")


def run() -> dict:
    apply = _apply()
    _validate_geo()
    currency = Currency.objects.filter(symbol="RUB").first()
    if currency is None:
        raise SystemExit("ERROR: Currency RUB not found")
    ps = PaymentSystem.objects.filter(name=PS_NAME, currency=currency).first()
    if ps is None:
        raise SystemExit("ERROR: PaymentSystem Ozon RUB not found")
    trader = _trader()

    print("=" * 60)
    print(f"mnotka Ozon transgran {GEO} {BANK} mdr {MDR}% APPLY={int(apply)}")
    print("=" * 60)
    _print_current(trader, ps)
    if not apply:
        print("Dry run. Re-run with APPLY=1.")
        print("DONE")
        return {}

    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    with transaction.atomic():
        if not ps.in_on:
            ps.in_on = True
            ps.save(update_fields=["in_on"])
        _ensure_rate(trader, ps)
        _ensure_group(trader, currency, ps, traffic)
        _append_cascade(ps, trader)

    print("после:")
    _print_current(trader, ps)
    print("Add a live card or phone on group mnotka Ozon. Orders start only after that requisite is active.")
    print("DONE")
    return {
        "trader": trader.user.username,
        "mdr": str(MDR),
        "geo": GEO,
        "bank": BANK,
    }


if not str(__name__).startswith("basics."):
    run()
