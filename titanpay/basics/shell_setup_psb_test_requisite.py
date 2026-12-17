"""Тестовый реквизит под PaymentSystem PSB (RUB) для интеграции мерчанта.

Для ветки Melbet: карта + телефон (+992…) + bank_name, чтобы H2H и
hosted PSB mobcom page могли отработать без живого трейдера.

Создаёт:
  - PaymentSystem PSB (RUB), если нет
  - трейдера psb_test с балансом USDT
  - активную группу + placeholder card/phone под PSB
  - TraderTeamRates + RoutingCascade (только этот трейдер)
  - опционально MerchantSolution на указанного мерчанта

Запуск:
  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_psb_test_requisite.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_psb_test_requisite.py

Env:
  APPLY=1
  PSB_TEST_TRADER=psb_test
  PSB_TEST_PASSWORD=...
  PSB_TEST_MERCHANT=pipaym          — линкует MerchantSolution
  PSB_TEST_BANK=Babilon             — bank_name (mobcom) или Vasl Bank
  PSB_TEST_PHONE=+992918518283      — TJ phone для deeplink
  PSB_TEST_MDR_IN / PSB_TEST_MDR_OUT (default 7)
  PSB_TEST_TRADER_MDR (default 5)
  PSB_TEST_MIN_IN / PSB_TEST_MAX_IN (default 100 / 125000)
  PSB_TEST_BALANCE_USDT (default 50000)
"""
from __future__ import annotations

import datetime
import os
import secrets
import string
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
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant
from payments.models import RoutingCascade, RoutingCascadeSlot

APPLY = os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}

PSB_NAME = "PSB"
TRADER_USERNAME = os.environ.get("PSB_TEST_TRADER", "psb_test").strip() or "psb_test"
TRADER_PASSWORD = os.environ.get("PSB_TEST_PASSWORD", "").strip()
TEAM_NAME = os.environ.get("PSB_TEST_TEAM", "PSB Test").strip() or "PSB Test"
MERCHANT_USERNAME = os.environ.get("PSB_TEST_MERCHANT", "").strip()
TRAFFIC_NAME = os.environ.get("PSB_TEST_TRAFFIC", "Standard").strip() or "Standard"
GROUP_OWNER = os.environ.get("PSB_TEST_OWNER", "PSB Test Drop").strip() or "PSB Test Drop"
BANK_NAME = os.environ.get("PSB_TEST_BANK", "Babilon").strip() or "Babilon"
TEST_PHONE = os.environ.get("PSB_TEST_PHONE", "+992918518283").strip() or "+992918518283"

MDR_IN = Decimal(os.environ.get("PSB_TEST_MDR_IN", "7"))
MDR_OUT = Decimal(os.environ.get("PSB_TEST_MDR_OUT", "7"))
TRADER_MDR = Decimal(os.environ.get("PSB_TEST_TRADER_MDR", "5"))
BALANCE_USDT = Decimal(os.environ.get("PSB_TEST_BALANCE_USDT", "50000"))

LIMITS = {
    "min_limit_in": Decimal(os.environ.get("PSB_TEST_MIN_IN", "100")),
    "max_limit_in": Decimal(os.environ.get("PSB_TEST_MAX_IN", "125000")),
    "min_limit_out": Decimal(os.environ.get("PSB_TEST_MIN_OUT", "100")),
    "max_limit_out": Decimal(os.environ.get("PSB_TEST_MAX_OUT", "125000")),
}

PS_FIELDS = {
    "card_number": {"regex": r"^\d{13,19}$", "pattern": "card"},
    "phone": {"regex": r"^.+$", "pattern": "phone"},
    "owner": {"regex": r"^.+$", "pattern": "holder"},
    "bank": {"regex": r"^.+$", "pattern": "bank"},
}


def _password() -> str:
    if TRADER_PASSWORD:
        return TRADER_PASSWORD
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(16))


def _digits(n: int) -> str:
    return str(uuid.uuid4().int % 10**n).zfill(n)


def _ensure_ps(currency: Currency) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=PSB_NAME, currency=currency).first()
    defaults = {
        "usdt_exchange_rate": Decimal("100"),
        "expired_time_in": datetime.timedelta(minutes=15),
        "arbitrage_time_in": datetime.timedelta(minutes=30),
        "auto_close_amount": Decimal("-1"),
        "expired_time_out": datetime.timedelta(minutes=15),
        "confirm_time_out": datetime.timedelta(minutes=15),
        "constrain_time_out": datetime.timedelta(hours=4),
        "in_on": True,
        "out_on": False,
        "sbp_compatible": True,
        "required_fields": PS_FIELDS,
    }
    if ps is None:
        if not APPLY:
            print(f"  + PaymentSystem {PSB_NAME} (dry-run)")
            return PaymentSystem(name=PSB_NAME, currency=currency, **defaults)
        ps = PaymentSystem.objects.create(name=PSB_NAME, currency=currency, **defaults)
        print(f"  + PaymentSystem {PSB_NAME} ({ps.id})")
        return ps
    changed = False
    if not ps.in_on:
        ps.in_on = True
        changed = True
    if not ps.required_fields:
        ps.required_fields = PS_FIELDS
        changed = True
    if changed and APPLY:
        ps.save()
    print(f"  ~ PaymentSystem {PSB_NAME} ({ps.id})")
    return ps


def _ensure_trader(language: Language, currency: Currency) -> tuple[Trader, str]:
    password = _password()
    user = User.objects.filter(username__iexact=TRADER_USERNAME).first()
    if user is None:
        if not APPLY:
            print(f"  + user {TRADER_USERNAME} (dry-run)")
            team = TraderTeam(name=TEAM_NAME)
            trader = Trader(user=User(username=TRADER_USERNAME), team=team, currency=currency, language=language)
            return trader, password
        user = User.objects.create_user(
            username=TRADER_USERNAME,
            email=f"{TRADER_USERNAME}@trader.local",
            password=password,
            first_name="PSB",
            last_name="Test",
            is_active=True,
        )
        print(f"  + user {TRADER_USERNAME}")
    else:
        if APPLY and TRADER_PASSWORD:
            user.set_password(password)
            user.save(update_fields=["password"])
        print(f"  ~ user {TRADER_USERNAME}")

    team = TraderTeam.objects.filter(name=TEAM_NAME).first()
    if team is None:
        if not APPLY:
            team = TraderTeam(name=TEAM_NAME)
        else:
            team = TraderTeam.objects.create(name=TEAM_NAME)
            print(f"  + team {TEAM_NAME}")
    else:
        print(f"  ~ team {TEAM_NAME}")

    trader = Trader.objects.filter(user=user).first()
    if trader is None:
        if not APPLY:
            trader = Trader(user=user, team=team, currency=currency, language=language)
            return trader, password
        bal = Balance.objects.create(type=0, amount=BALANCE_USDT)
        fr = Balance.objects.create(type=1, amount=Decimal("0"))
        create_kwargs = dict(
            user=user,
            language=language,
            team=team,
            balance_usdt=bal,
            frozen_balance_usdt=fr,
            currency=currency,
            is_boss=True,
            blocked=False,
        )
        if "manual_mode" in {f.name for f in Trader._meta.fields}:
            create_kwargs["manual_mode"] = True
        trader = Trader.objects.create(**create_kwargs)
        print(f"  + trader {TRADER_USERNAME} balance_usdt={BALANCE_USDT}")
    else:
        trader.team = team
        trader.currency = currency
        trader.blocked = False
        update_fields = ["team", "currency", "blocked"]
        if hasattr(trader, "manual_mode"):
            trader.manual_mode = True
            update_fields.append("manual_mode")
        if APPLY:
            trader.save(update_fields=update_fields)
            if trader.balance_usdt and trader.balance_usdt.amount < BALANCE_USDT:
                trader.balance_usdt.amount = BALANCE_USDT
                trader.balance_usdt.save(update_fields=["amount"])
                print(f"  ~ balance_usdt → {BALANCE_USDT}")
        print(f"  ~ trader {TRADER_USERNAME}")
    return trader, password


def _ensure_rate(team: TraderTeam, ps: PaymentSystem) -> None:
    if not APPLY or not getattr(ps, "pk", None) or not getattr(team, "pk", None):
        print(f"  ~ rate {ps.name} trader_mdr={TRADER_MDR}%")
        return
    rate, created = TraderTeamRates.objects.get_or_create(
        team=team,
        payment_system=ps,
        defaults={"mdr_in": TRADER_MDR, "mdr_out": TRADER_MDR},
    )
    rate.mdr_in = TRADER_MDR
    rate.mdr_out = TRADER_MDR
    rate.save(update_fields=["mdr_in", "mdr_out"])
    print(f"  {'+' if created else '~'} rate {ps.name} {TRADER_MDR}%")


def _ensure_cascade(ps: PaymentSystem, trader: Trader) -> None:
    if not APPLY or not getattr(ps, "pk", None) or not getattr(trader, "pk", None):
        print(f"  ~ cascade {PSB_NAME}: only {TRADER_USERNAME} (dry-run)")
        return
    cascade, _ = RoutingCascade.objects.get_or_create(payment_system=ps, merchant=None)
    cascade.slots.all().delete()
    RoutingCascadeSlot.objects.create(cascade=cascade, trader=trader, position=0)
    print(f"  ~ cascade {PSB_NAME}: only {trader.user.username}")


def _ensure_group_and_detail(
    trader: Trader,
    currency: Currency,
    ps: PaymentSystem,
    traffic: TrafficType,
) -> PaymentDetails | None:
    if not APPLY or not getattr(ps, "pk", None) or not getattr(trader, "pk", None):
        print(f"  + group/detail under {PSB_NAME} bank={BANK_NAME} phone={TEST_PHONE} (dry-run)")
        return None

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
        min_amount_out=Decimal("100"),
        max_amount_out=Decimal("5000000"),
        work_type="by_card",
        deposit_number_on=False,
        amount_diff=0,
        deal_interval_sec=0,
        limit_per_period=Decimal("999999999"),
        current_volume=0,
        auto_live=timezone.now(),
    )
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            trader=trader,
            currency=currency,
            payment_system=ps,
            **fields,
        )
        print(f"  + group {group.id} owner={GROUP_OWNER}")
    else:
        for key, value in fields.items():
            setattr(group, key, value)
        group.save()
        print(f"  ~ group {group.id} owner={GROUP_OWNER}")

    if not group.allowed_traffic.filter(pk=traffic.pk).exists():
        group.allowed_traffic.add(traffic)

    detail = PaymentDetails.objects.filter(group=group, status=1).first()
    if detail is not None:
        detail.bank_name = BANK_NAME
        detail.phone = TEST_PHONE
        if not detail.card_number:
            card = _digits(16)
            while PaymentDetails.objects.filter(card_number=card, status=1).exists():
                card = _digits(16)
            detail.card_number = card
        detail.sberpay_enabled = False
        detail.sbp_enabled = False
        detail.amount = Decimal("999999999")
        detail.save()
        print(f"  ~ detail {detail.id} card={detail.card_number} phone={detail.phone} bank={detail.bank_name}")
        return detail

    card = _digits(16)
    while PaymentDetails.objects.filter(card_number=card, status=1).exists():
        card = _digits(16)

    detail = PaymentDetails.objects.create(
        group=group,
        status=1,
        amount=Decimal("999999999"),
        card_number=card,
        phone=TEST_PHONE,
        deposit_number=_digits(20),
        bank_name=BANK_NAME,
        sberpay_enabled=False,
        sbp_enabled=False,
    )
    print(f"  + detail {detail.id} card={card} phone={TEST_PHONE} bank={BANK_NAME}")
    return detail


def _wire_merchant(ps: PaymentSystem, traffic: TrafficType) -> None:
    if not MERCHANT_USERNAME:
        print("  · merchant skip (set PSB_TEST_MERCHANT to link MerchantSolution)")
        return
    merchant = Merchant.objects.filter(user__username=MERCHANT_USERNAME).first()
    if merchant is None:
        print(f"  ! merchant {MERCHANT_USERNAME} not found — create merchant first")
        print("    tip: shell_create_pipaym_merchant.py for pipaym")
        return
    if not APPLY or not getattr(ps, "pk", None):
        print(f"  ~ MerchantSolution {MERCHANT_USERNAME}/{PSB_NAME} mdr={MDR_IN}% (dry-run)")
        return
    ensure_merchant_solution(
        merchant,
        ps,
        traffic,
        overwrite_limits=True,
        overwrite_mdr=True,
        limits=LIMITS,
        mdr_in=MDR_IN,
        mdr_out=MDR_OUT,
    )
    print(f"  ~ MerchantSolution {MERCHANT_USERNAME}/{PSB_NAME} mdr_in={MDR_IN}%")


@transaction.atomic
def run() -> dict:
    print("=" * 60)
    print(f"PSB test requisite (Melbet)  APPLY={int(APPLY)}")
    print(f"trader={TRADER_USERNAME} team={TEAM_NAME} merchant={MERCHANT_USERNAME or '-'}")
    print(f"bank={BANK_NAME} phone={TEST_PHONE}")
    print("=" * 60)

    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name=TRAFFIC_NAME, defaults={"risk_level": 0})
    currency = Currency.objects.filter(symbol="RUB").first()
    if currency is None:
        if not APPLY:
            print("  + Currency RUB (dry-run)")
            currency = Currency(symbol="RUB", name="Russian Ruble")
        else:
            currency = Currency.objects.create(symbol="RUB", name="Russian Ruble")
            print("  + Currency RUB")
    else:
        print(f"  ~ Currency RUB ({currency.id})")

    trader, password = _ensure_trader(language, currency)
    ps = _ensure_ps(currency)
    if getattr(trader, "team", None) is not None:
        _ensure_rate(trader.team, ps)
    detail = _ensure_group_and_detail(trader, currency, ps, traffic)
    _ensure_cascade(ps, trader)
    _wire_merchant(ps, traffic)

    result = {
        "apply": APPLY,
        "trader": TRADER_USERNAME,
        "password": password if APPLY else None,
        "payment_system": PSB_NAME,
        "detail_id": str(detail.id) if detail is not None else None,
        "card_number": detail.card_number if detail is not None else None,
        "phone": detail.phone if detail is not None else None,
        "bank_name": detail.bank_name if detail is not None else None,
        "merchant": MERCHANT_USERNAME or None,
    }

    print("\n" + ("Done." if APPLY else "Dry run. Re-run with APPLY=1."))
    if APPLY:
        print(f"  trader login : {TRADER_USERNAME}")
        print(f"  password     : {password}")
        print(f"  PS           : {PSB_NAME}")
        if detail is not None:
            print(f"  card         : {detail.card_number}")
            print(f"  phone        : {detail.phone}")
            print(f"  bank         : {detail.bank_name}")
            print(f"  detail_id    : {detail.id}")
        print("  H2H smoke    : POST /api/v1/payments/in/h2h/")
        print("    currency=RUB  payment_system=PSB  ftd=false")
        print("  diagnose     : python manage.py diagnose_routing <merchant> --ps PSB --amount 5000")
        if not MERCHANT_USERNAME:
            print("  tip: PSB_TEST_MERCHANT=pipaym APPLY=1 to attach MerchantSolution")
    return result


run()
