"""Создать локальный PHONEKZT для второго Astrum и Prochub.

Что делает:
  - создаёт/включает PaymentSystem PHONEKZT KZT
  - создаёт MerchantSolution для MERCHANT_USERNAMES
  - создаёт TraderTeamRates + виртуальные группы PHONEKZT для astrum_local_kzt и prochub1

Dry-run:
  docker compose exec -T app python manage.py shell \
    < titanpay/basics/shell_setup_local_phonekzt.py

Apply:
  docker compose exec -T -e APPLY=1 app python manage.py shell \
    < titanpay/basics/shell_setup_local_phonekzt.py
"""
from __future__ import annotations

import datetime
import os
import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.utils import timezone

from basics.models import Currency, PaymentDetails, PaymentDetailsGroup, PaymentSystem, Trader, TraderTeamRates, TrafficType
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant, MerchantSolution
from payments.astrum_client import astrum_local_trader_username
from payments.prochub_client import prochub_trader_username

APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes"}
PHONE_PS_NAME = (getattr(settings, "PHONE_KZT_PS_NAME", None) or "PHONEKZT").strip() or "PHONEKZT"
CARD_PS_NAME = (getattr(settings, "C2C_NAME", None) or "C2C").strip() or "C2C"
TRAFFIC_NAME = "Standard"
DEFAULT_MDR = Decimal("6.00")


def _merchant_usernames() -> list[str]:
    raw = os.environ.get("MERCHANT_USERNAMES", "pandapay_local_kzt,aggrepay").strip()
    return [p.strip() for p in str(raw).split(",") if p.strip()]


def _unique_phone() -> str:
    tail = str(uuid.uuid4().int % 10**10).zfill(10)
    return f"+7{tail}"


def _ensure_phone_ps(kzt: Currency, card_ps: PaymentSystem | None) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=PHONE_PS_NAME, currency=kzt).first()
    rate = card_ps.usdt_exchange_rate if card_ps is not None else Decimal("500")
    fields = {
        "required_fields": {"phone": {"regex": r"^\+?\d{10,15}$", "pattern": "Phone number"}},
        "usdt_exchange_rate": rate,
        "expired_time_in": datetime.timedelta(minutes=15),
        "expired_time_out": datetime.timedelta(minutes=10),
        "confirm_time_out": datetime.timedelta(minutes=10),
        "constrain_time_out": datetime.timedelta(hours=4),
        "in_on": True,
        "out_on": False,
        "sbp_compatible": False,
    }
    if ps is None:
        return PaymentSystem.objects.create(name=PHONE_PS_NAME, currency=kzt, **fields)
    changed = []
    for key, value in fields.items():
        if getattr(ps, key) != value:
            setattr(ps, key, value)
            changed.append(key)
    if changed:
        ps.save(update_fields=changed)
    return ps


def _limits_from_card_solution(merchant: Merchant, card_ps: PaymentSystem | None) -> dict:
    src = None
    if card_ps is not None:
        src = MerchantSolution.objects.filter(merchant=merchant, payment_system=card_ps, ftd=False).first()
        if src is None:
            src = MerchantSolution.objects.filter(merchant=merchant, payment_system=card_ps).first()
    if src is None:
        return {
            "min_limit_in": Decimal("1000"),
            "max_limit_in": Decimal("1000000"),
            "min_limit_out": Decimal("1000"),
            "max_limit_out": Decimal("1000000"),
        }
    return {
        "min_limit_in": src.min_limit_in,
        "max_limit_in": src.max_limit_in,
        "min_limit_out": src.min_limit_out,
        "max_limit_out": src.max_limit_out,
    }


def _ensure_group_for_ps(trader: Trader, ps: PaymentSystem, traffic: TrafficType, donor_ps: PaymentSystem | None) -> None:
    donor_group = None
    if donor_ps is not None:
        donor_group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=donor_ps, currency=ps.currency).first()
    group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps, currency=ps.currency).first()
    in_active = True
    min_amount_in = getattr(donor_group, "min_amount_in", Decimal("1000")) if donor_group else Decimal("1000")
    max_amount_in = getattr(donor_group, "max_amount_in", Decimal("1000000")) if donor_group else Decimal("1000000")
    limit_per_period = getattr(donor_group, "limit_per_period", Decimal("50000000")) if donor_group else Decimal("50000000")
    owner = f"{trader.user.username} {ps.name}"
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            owner=owner,
            trader=trader,
            currency=ps.currency,
            payment_system=ps,
            status=1,
            amount=Decimal("9999999"),
            in_active=in_active,
            out_active=False,
            min_amount_in=min_amount_in,
            max_amount_in=max_amount_in,
            work_type="by_card",
            deposit_number_on=False,
            auto_live=timezone.now(),
            limit_per_period=limit_per_period,
        )
        group.allowed_traffic.add(traffic)
        print(f"  + group {trader.user.username} {ps.name} {group.id}")
    else:
        changed = []
        for field, value in (
            ("status", 1),
            ("in_active", in_active),
            ("out_active", False),
            ("min_amount_in", min_amount_in),
            ("max_amount_in", max_amount_in),
            ("limit_per_period", limit_per_period),
        ):
            if getattr(group, field) != value:
                setattr(group, field, value)
                changed.append(field)
        group.auto_live = timezone.now()
        changed.append("auto_live")
        if changed:
            group.save(update_fields=list(dict.fromkeys(changed)))
        if not group.allowed_traffic.filter(pk=traffic.pk).exists():
            group.allowed_traffic.add(traffic)
        print(f"  ~ group {trader.user.username} {ps.name} {group.id} in_active={group.in_active}")
    if not PaymentDetails.objects.filter(group=group, status=1).exists():
        phone = _unique_phone()
        PaymentDetails.objects.create(
            group=group,
            status=1,
            amount=Decimal("9999999"),
            phone=phone,
            deposit_number=str(uuid.uuid4().int % 10**20).zfill(20),
            sberpay_enabled=False,
            sbp_enabled=False,
        )
        print(f"    + stub phone {phone}")


def run() -> None:
    print(f"=== local PHONEKZT APPLY={int(APPLY)} ===")
    kzt = Currency.objects.filter(symbol="KZT").first()
    if kzt is None:
        print("! no KZT currency")
        return
    card_ps = PaymentSystem.objects.filter(name=CARD_PS_NAME, currency=kzt).first()
    if card_ps is None:
        print(f"! donor PaymentSystem {CARD_PS_NAME} KZT not found")
        return
    exists = PaymentSystem.objects.filter(name=PHONE_PS_NAME, currency=kzt).exists()
    print(f"phone ps exists={int(exists)} merchants={_merchant_usernames()}")
    if not APPLY:
        print("dry-run only. APPLY=1 will create PHONEKZT, MerchantSolution, rates and groups.")
        return

    phone_ps = _ensure_phone_ps(kzt, card_ps)
    print(f"phone ps {phone_ps.id} rate={phone_ps.usdt_exchange_rate}")
    traffic, _ = TrafficType.objects.get_or_create(name=TRAFFIC_NAME, defaults={"risk_level": 0})

    for trader_username in (astrum_local_trader_username(), prochub_trader_username()):
        user = User.objects.filter(username=trader_username).first()
        trader = Trader.objects.filter(user=user).select_related("team").first() if user else None
        if trader is None:
            print(f"  ! trader {trader_username} not found")
            continue
        if trader.team_id:
            donor_rate = TraderTeamRates.objects.filter(team=trader.team, payment_system=card_ps).first()
            mdr_in = donor_rate.mdr_in if donor_rate is not None else DEFAULT_MDR
            rate, _ = TraderTeamRates.objects.get_or_create(
                team=trader.team,
                payment_system=phone_ps,
                defaults={"mdr_in": mdr_in, "mdr_out": Decimal("0")},
            )
            if rate.mdr_in != mdr_in:
                rate.mdr_in = mdr_in
                rate.save(update_fields=["mdr_in"])
            print(f"  ~ rate {trader.team.name} {phone_ps.name} mdr_in={rate.mdr_in}")
        _ensure_group_for_ps(trader, phone_ps, traffic, donor_ps=card_ps)

    for uname in _merchant_usernames():
        user = User.objects.filter(username=uname).first()
        merchant = Merchant.objects.filter(user=user).first() if user else None
        if merchant is None:
            print(f"  ! merchant {uname} not found")
            continue
        ensure_merchant_solution(
            merchant,
            phone_ps,
            traffic,
            overwrite_limits=False,
            limits=_limits_from_card_solution(merchant, card_ps),
            mdr_in=Decimal("8.5"),
        )
    print("DONE")


run()
