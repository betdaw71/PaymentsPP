"""Кабинет трейдера Triada на методе NSPKQR (nspkmt / SBP_QR).

Triada отдаёт ссылку НСПК QR. Группа становится первой в каскаде NSPKQR,
чтобы депозит 1xbet брал реквизит отсюда. Fynzah остаётся следующим слотом.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_triada.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_triada.py

Перед живым трафиком в .env:
  TRIADA_API_KEY, TRIADA_SECRET
  TRIADA_PAYMENT_OPTION=SBP_QR
"""
from __future__ import annotations

import os
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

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
from payments.models import RoutingCascade, RoutingCascadeSlot
from payments.triada_client import triada_callback_url, triada_trader_username

PS_NAME = os.environ.get("XBET_NSPK_PS_NAME", "NSPKQR")
TRADER_USER = triada_trader_username()
TRADER_PASSWORD = os.environ.get("TRIADA_TRADER_PASSWORD", "TriadaShop_2026!")
SHOP_MDR = Decimal(os.environ.get("TRIADA_SHOP_MDR", "12.5"))
PLACEHOLDER_LINK = "https://qr.nspk.ru/triada"


def _digits(n: int) -> str:
    return str(uuid.uuid4().int % 10**n).zfill(n)


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def ensure_trader(language: Language, currency: Currency) -> Trader:
    from usermanagement.models import SupportMember
    from usermanagement.scope import sees_all

    user, created = User.objects.get_or_create(
        username=TRADER_USER,
        defaults={"email": f"{TRADER_USER}@psp.local", "first_name": "Triada"},
    )
    user.first_name = "Triada"
    user.set_password(TRADER_PASSWORD)
    user.save(update_fields=["password", "first_name"])
    print(f"  {'+' if created else '~'} user {TRADER_USER}")
    team = TraderTeam.objects.filter(name="Triada").first()
    if team is None:
        team = TraderTeam.objects.create(name="Triada", rate_in=SHOP_MDR, rate_out=SHOP_MDR)
        print("  + team Triada")
    else:
        team.rate_in = SHOP_MDR
        team.rate_out = SHOP_MDR
        team.save(update_fields=["rate_in", "rate_out"])
        print("  ~ team Triada")
    trader = Trader.objects.filter(user=user).first()
    if trader is None:
        trader = Trader.objects.create(
            user=user,
            team=team,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("100000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            language=language,
            currency=currency,
            is_boss=True,
            blocked=False,
            manual_mode=True,
            credit_limit=Decimal("50000"),
        )
        print(f"  + trader {TRADER_USER}")
    else:
        trader.team = team
        trader.currency = currency
        trader.is_boss = True
        trader.manual_mode = True
        trader.blocked = False
        trader.save(update_fields=["team", "currency", "is_boss", "manual_mode", "blocked"])
        print(f"  ~ trader {TRADER_USER}")
    for member in SupportMember.objects.filter(is_head=True).select_related("user"):
        if not sees_all(member):
            continue
        member.controlled_teams.add(team)
        print(f"  + team on head {member.user.username}")
    return trader


def ensure_group(trader: Trader, currency: Currency, ps: PaymentSystem, traffic: TrafficType) -> None:
    group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps, currency=currency).first()
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            owner="Triada NSPKQR",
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
        print("  + group NSPKQR")
    else:
        group.status = 1
        group.in_active = True
        group.owner = "Triada NSPKQR"
        group.save(update_fields=["status", "in_active", "owner"])
        print("  ~ group NSPKQR")
    if not group.allowed_traffic.filter(pk=traffic.pk).exists():
        group.allowed_traffic.add(traffic)
    if not PaymentDetails.objects.filter(group=group, status=1).exists():
        PaymentDetails.objects.create(
            group=group,
            status=1,
            amount=Decimal("999999999"),
            qr_payload=PLACEHOLDER_LINK,
            deposit_number=_digits(20),
            bank_name="NSPK",
            sberpay_enabled=False,
            sbp_enabled=False,
        )
        print("  + placeholder requisite")


def ensure_first_slot(ps: PaymentSystem, trader: Trader) -> None:
    cascade, _ = RoutingCascade.objects.get_or_create(payment_system=ps, merchant=None)
    existing = list(cascade.slots.order_by("position"))
    kept = []
    seen_traders = {trader.id}
    seen_teams = set()
    for slot in existing:
        if slot.trader_id:
            if slot.trader_id in seen_traders:
                continue
            seen_traders.add(slot.trader_id)
            kept.append((slot.trader_id, None))
        elif slot.team_id and slot.team_id not in seen_teams:
            seen_teams.add(slot.team_id)
            kept.append((None, slot.team_id))
    cascade.slots.all().delete()
    RoutingCascadeSlot.objects.create(cascade=cascade, trader=trader, position=0)
    for index, (trader_id, team_id) in enumerate(kept, start=1):
        RoutingCascadeSlot.objects.create(
            cascade=cascade,
            trader_id=trader_id,
            team_id=team_id,
            position=index,
        )
    print(f"  ~ cascade NSPKQR: Triada first, then {len(kept)} more")


def run() -> None:
    print("=" * 60)
    print(f"Triada setup APPLY={int(_apply())} method={PS_NAME}")
    print(f"shop mdr {SHOP_MDR}%")
    print(f"callback {triada_callback_url()}")
    print("=" * 60)
    if not _apply():
        print(f"  trader {TRADER_USER}")
        print("Dry run. Re-run with APPLY=1.")
        return
    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    currency, _ = Currency.objects.get_or_create(symbol="RUB", defaults={"name": "Russian Ruble"})
    ps = PaymentSystem.objects.filter(name=PS_NAME, currency=currency).first()
    if ps is None:
        print(f"  ! PaymentSystem {PS_NAME} is missing. Run shell_setup_1xbet_nspk.py first.")
        return
    with transaction.atomic():
        trader = ensure_trader(language, currency)
        rate, _ = TraderTeamRates.objects.get_or_create(
            team=trader.team,
            payment_system=ps,
            defaults={"mdr_in": SHOP_MDR, "mdr_out": SHOP_MDR},
        )
        rate.mdr_in = SHOP_MDR
        rate.mdr_out = SHOP_MDR
        rate.save(update_fields=["mdr_in", "mdr_out"])
        ensure_group(trader, currency, ps, traffic)
        ensure_first_slot(ps, trader)
    print("Done.")
    print(f"  login {TRADER_USER}")
    print("Set TRIADA_API_KEY and TRIADA_SECRET, then rebuild app.")


run()
