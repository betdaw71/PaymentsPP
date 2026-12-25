"""Кабинет трейдера Fynzah: NSPKQR и трансгран C2CKZT.

Fynzah (Paayzen) отдаёт ссылку НСПК и карту C2CKZT методом m2c_c2c_kz.
Группа NSPKQR остаётся первой в своём каскаде. Группа C2CKZT только создаётся,
чтобы её можно было поставить в каскад на сайте. Порядок C2CKZT скрипт не меняет.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_fynzah.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_fynzah.py

Перед живым трафиком в .env:
  FYNZAH_API_TOKEN, FYNZAH_SECRET, FYNZAH_MERCHANT_ID
  FYNZAH_NSPK_METHOD=nspk   (или nspk_m / nspk_std, как включено в кабинете Fynzah)
  FYNZAH_C2CKZT_METHOD=m2c_c2c_kz
  FYNZAH_C2CKZT_MDR=...     ставка команды на C2CKZT; без неё существующая ставка не трогается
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
from payments.fynzah_client import fynzah_callback_url, fynzah_trader_username
from payments.models import RoutingCascade, RoutingCascadeSlot

PS_NAME = os.environ.get("XBET_NSPK_PS_NAME", "NSPKQR")
TRADER_USER = fynzah_trader_username()
TRADER_PASSWORD = os.environ.get("FYNZAH_TRADER_PASSWORD", "FynzahShop_2026!")
SHOP_MDR = Decimal(os.environ.get("FYNZAH_SHOP_MDR", "1"))
C2CKZT_MDR_RAW = (os.environ.get("FYNZAH_C2CKZT_MDR") or "").strip()
C2CKZT_PS_NAME = os.environ.get("C2CKZT_NAME", "C2CKZT")
PLACEHOLDER_LINK = "https://qr.nspk.ru/fynzah"
PLACEHOLDER_CARD = "4400000000000002"


def _digits(n: int) -> str:
    return str(uuid.uuid4().int % 10**n).zfill(n)


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def ensure_trader(language: Language, currency: Currency) -> Trader:
    from usermanagement.models import SupportMember
    from usermanagement.scope import sees_all

    user, created = User.objects.get_or_create(
        username=TRADER_USER,
        defaults={"email": f"{TRADER_USER}@psp.local", "first_name": "Fynzah"},
    )
    user.first_name = "Fynzah"
    user.set_password(TRADER_PASSWORD)
    user.save(update_fields=["password", "first_name"])
    print(f"  {'+' if created else '~'} user {TRADER_USER}")
    team = TraderTeam.objects.filter(name="Fynzah").first()
    if team is None:
        team = TraderTeam.objects.create(name="Fynzah", rate_in=SHOP_MDR, rate_out=SHOP_MDR)
        print("  + team Fynzah")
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
            owner="Fynzah NSPKQR",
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
        group.owner = "Fynzah NSPKQR"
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


def ensure_c2ckzt_group(trader: Trader, currency: Currency, ps: PaymentSystem, traffic: TrafficType) -> None:
    group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps, currency=currency).first()
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            owner="Fynzah C2CKZT",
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
        print("  + group C2CKZT")
    else:
        group.status = 1
        group.in_active = True
        group.owner = "Fynzah C2CKZT"
        group.save(update_fields=["status", "in_active", "owner"])
        print("  ~ group C2CKZT")
    if not group.allowed_traffic.filter(pk=traffic.pk).exists():
        group.allowed_traffic.add(traffic)
    if not PaymentDetails.objects.filter(group=group, status=1, card_number__isnull=False).exists():
        PaymentDetails.objects.create(
            group=group,
            status=1,
            amount=Decimal("999999999"),
            card_number=PLACEHOLDER_CARD,
            deposit_number=_digits(20),
            bank_name="Kaspi Bank",
            sberpay_enabled=False,
            sbp_enabled=False,
        )
        print("  + placeholder card")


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
    print(f"  ~ cascade NSPKQR: Fynzah first, then {len(kept)} more")


def run() -> None:
    print("=" * 60)
    print(f"Fynzah setup APPLY={int(_apply())} method={PS_NAME}")
    print(f"shop mdr {SHOP_MDR}%")
    print(f"c2ckzt mdr {C2CKZT_MDR_RAW or 'unchanged'}")
    print(f"callback {fynzah_callback_url()}")
    print("=" * 60)
    if not _apply():
        print(f"  trader {TRADER_USER}")
        print("Dry run. Re-run with APPLY=1.")
        return
    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    currency, _ = Currency.objects.get_or_create(symbol="RUB", defaults={"name": "Russian Ruble"})
    ps = PaymentSystem.objects.filter(name=PS_NAME, currency=currency).first()
    kzt, _ = Currency.objects.get_or_create(symbol="KZT", defaults={"name": "Kazakhstani Tenge"})
    c2ckzt = PaymentSystem.objects.filter(name=C2CKZT_PS_NAME, currency=kzt).first()
    if ps is None and c2ckzt is None:
        print(f"  ! PaymentSystem {PS_NAME} and {C2CKZT_PS_NAME} are missing.")
        return
    with transaction.atomic():
        trader = ensure_trader(language, currency)
        if ps is None:
            print(f"  ! PaymentSystem {PS_NAME} is missing. Run shell_setup_1xbet_nspk.py first.")
        else:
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
        if c2ckzt is None:
            print(f"  ! PaymentSystem {C2CKZT_PS_NAME} is missing.")
        else:
            if C2CKZT_MDR_RAW:
                c2ckzt_mdr = Decimal(C2CKZT_MDR_RAW)
                kzt_rate, _ = TraderTeamRates.objects.get_or_create(
                    team=trader.team,
                    payment_system=c2ckzt,
                    defaults={"mdr_in": c2ckzt_mdr, "mdr_out": c2ckzt_mdr},
                )
                kzt_rate.mdr_in = c2ckzt_mdr
                kzt_rate.save(update_fields=["mdr_in"])
                print(f"  ~ C2CKZT mdr {c2ckzt_mdr}%")
            else:
                current = TraderTeamRates.objects.filter(team=trader.team, payment_system=c2ckzt).first()
                if current is None:
                    print("  ! C2CKZT team rate is not set. Pass FYNZAH_C2CKZT_MDR to write it.")
                else:
                    print(f"  = C2CKZT mdr {current.mdr_in}%")
            ensure_c2ckzt_group(trader, kzt, c2ckzt, traffic)
            print("  = C2CKZT cascade order unchanged")
    print("Done.")
    print(f"  login {TRADER_USER}")
    print(f"  password {TRADER_PASSWORD}")
    print("Set FYNZAH_API_TOKEN, FYNZAH_SECRET, FYNZAH_MERCHANT_ID, then rebuild app.")


run()
