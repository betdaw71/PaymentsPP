"""Трейдер clownpay: Vasl 5.5%, Dushanbe City 9%, PSB / Gazprombank / Uralsib 5.5%.

Создаёт команду, логин, ставки и группы Vasl Bank и Dushanbe City Bank.
Реквизиты не подставляет: трейдер добавляет живые карты и телефоны в кабинете.
Каскад PSB / Uralsib / Gazprombank не очищает. Если каскад уже сохранён,
clownpay добавляется в конец, остальные слоты остаются.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_clownpay.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_clownpay.py

Пароль печатается один раз, когда логин создан. Повторный запуск пароль не меняет,
пока не задан CLOWNPAY_PASSWORD.
Кошелёк пополнения в скрипт не входит: его нет в запросе.
"""
from __future__ import annotations

import datetime
import os
import secrets
import string
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction

from appeals.models import AppealCounterparty, AppealCounterpartyRole
from basics.models import (
    Balance,
    Currency,
    Language,
    PaymentDetailsGroup,
    PaymentSystem,
    Trader,
    TraderTeam,
    TraderTeamRates,
    TrafficType,
)
from payments.models import RoutingCascade, RoutingCascadeSlot

def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}

TRADER_USERNAME = os.environ.get("CLOWNPAY_USERNAME", "clownpay").strip() or "clownpay"
TEAM_NAME = os.environ.get("CLOWNPAY_TEAM_NAME", "clownpay").strip() or "clownpay"
TRADER_PASSWORD = os.environ.get("CLOWNPAY_PASSWORD", "").strip()

RATES = (
    ("Vasl Bank", Decimal("5.5")),
    ("Dushanbe City Bank", Decimal("9")),
    ("PSB", Decimal("5.5")),
    ("Gazprombank", Decimal("5.5")),
    ("Uralsib", Decimal("5.5")),
)
GROUP_BANKS = ("Vasl Bank", "Dushanbe City Bank")
CASCADE_PS = ("PSB", "Uralsib", "Gazprombank")

PS_FIELDS = {
    "phone": {"regex": r"^.+$", "pattern": "phone"},
    "card_number": {"regex": r"^\d{13,19}$", "pattern": "card"},
    "owner": {"regex": r"^.+$", "pattern": "holder"},
    "bank": {"regex": r"^.+$", "pattern": "bank"},
}


def _password() -> str:
    if TRADER_PASSWORD:
        return TRADER_PASSWORD
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(16))


def _ensure_ps(currency: Currency, name: str) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=name, currency=currency).first()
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
        "sbp_compatible": False,
        "required_fields": PS_FIELDS,
    }
    if ps is None:
        source = PaymentSystem.objects.filter(name="PSB", currency=currency).first()
        if source is not None:
            defaults.update(
                usdt_exchange_rate=source.usdt_exchange_rate,
                expired_time_in=source.expired_time_in,
                arbitrage_time_in=source.arbitrage_time_in,
                auto_close_amount=source.auto_close_amount,
                expired_time_out=source.expired_time_out,
                confirm_time_out=source.confirm_time_out,
                constrain_time_out=source.constrain_time_out,
                required_fields=source.required_fields or PS_FIELDS,
            )
        if not _apply():
            print(f"  + PaymentSystem {name} (dry-run)")
            return PaymentSystem(name=name, currency=currency, **defaults)
        ps = PaymentSystem.objects.create(name=name, currency=currency, **defaults)
        print(f"  + PaymentSystem {name}")
        return ps
    fields = []
    if not ps.in_on:
        ps.in_on = True
        fields.append("in_on")
    if not ps.required_fields:
        ps.required_fields = PS_FIELDS
        fields.append("required_fields")
    if _apply() and fields:
        ps.save(update_fields=fields)
    print(f"  ~ PaymentSystem {name}")
    return ps


def _ensure_rate(team: TraderTeam, ps: PaymentSystem, mdr: Decimal) -> None:
    if not _apply() or not getattr(ps, "pk", None) or not getattr(team, "pk", None):
        print(f"  ~ rate {ps.name} {mdr}%")
        return
    rate, created = TraderTeamRates.objects.get_or_create(
        team=team,
        payment_system=ps,
        defaults={"mdr_in": mdr, "mdr_out": mdr},
    )
    rate.mdr_in = mdr
    rate.mdr_out = mdr
    rate.save(update_fields=["mdr_in", "mdr_out"])
    print(f"  {'+' if created else '~'} rate {ps.name} {mdr}%")


def _ensure_group(trader: Trader, currency: Currency, ps: PaymentSystem, traffic: TrafficType) -> None:
    owner = f"{TRADER_USERNAME} {ps.name}"
    if not _apply() or not getattr(ps, "pk", None) or not getattr(trader, "pk", None):
        print(f"  + group {ps.name} (dry-run)")
        return
    group = PaymentDetailsGroup.objects.filter(
        trader=trader,
        payment_system=ps,
        currency=currency,
        owner=owner,
    ).first()
    fields = dict(
        owner=owner,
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
    )
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            trader=trader,
            currency=currency,
            payment_system=ps,
            **fields,
        )
        print(f"  + group {ps.name}")
    else:
        for key, value in fields.items():
            setattr(group, key, value)
        group.save()
        print(f"  ~ group {ps.name}")
    if not group.allowed_traffic.filter(pk=traffic.pk).exists():
        group.allowed_traffic.add(traffic)


def _append_cascade(ps: PaymentSystem, trader: Trader) -> None:
    if not getattr(ps, "pk", None):
        print(f"  cascade {ps.name}: skip, payment system is new (dry-run)")
        return
    cascades = list(RoutingCascade.objects.filter(payment_system=ps).prefetch_related("slots"))
    if not cascades:
        print(f"  cascade {ps.name}: not saved, routing uses every team with a rate")
        return
    for cascade in cascades:
        scope = "default" if cascade.merchant_id is None else f"merchant {cascade.merchant_id}"
        if not _apply() or not getattr(trader, "pk", None):
            print(f"  cascade {ps.name} {scope}: append {TRADER_USERNAME} (dry-run)")
            continue
        if cascade.slots.filter(trader=trader).exists() or cascade.slots.filter(team=trader.team).exists():
            print(f"  cascade {ps.name} {scope}: {TRADER_USERNAME} already listed")
            continue
        last = cascade.slots.order_by("-position").first()
        position = 0 if last is None else last.position + 1
        RoutingCascadeSlot.objects.create(cascade=cascade, trader=trader, position=position)
        print(f"  + cascade {ps.name} {scope}: {TRADER_USERNAME} at {position}")


def _ensure_trader(language: Language, currency: Currency) -> tuple[Trader, str | None]:
    password = _password()
    created_login = False
    user = User.objects.filter(username__iexact=TRADER_USERNAME).first()
    if user is None:
        if not _apply():
            print(f"  + user {TRADER_USERNAME} (dry-run)")
            team = TraderTeam(name=TEAM_NAME, rate_in=Decimal("5.5"), rate_out=Decimal("5.5"))
            trader = Trader(user=User(username=TRADER_USERNAME), team=team, currency=currency, language=language)
            return trader, password
        user = User.objects.create_user(
            username=TRADER_USERNAME,
            email=f"{TRADER_USERNAME}@trader.local",
            password=password,
            first_name="clownpay",
            is_active=True,
        )
        created_login = True
        print(f"  + user {TRADER_USERNAME}")
    else:
        if _apply() and TRADER_PASSWORD:
            user.set_password(password)
            user.save(update_fields=["password"])
            created_login = True
        print(f"  ~ user {TRADER_USERNAME}")

    team = TraderTeam.objects.filter(name=TEAM_NAME).first()
    if team is None:
        if not _apply():
            team = TraderTeam(name=TEAM_NAME, rate_in=Decimal("5.5"), rate_out=Decimal("5.5"))
        else:
            team = TraderTeam.objects.create(name=TEAM_NAME, rate_in=Decimal("5.5"), rate_out=Decimal("5.5"))
            print(f"  + team {TEAM_NAME}")
    else:
        print(f"  ~ team {TEAM_NAME}")

    trader = Trader.objects.filter(user=user).first() if user is not None and getattr(user, "pk", None) else None
    if trader is None:
        if not _apply():
            trader = Trader(user=user or User(username=TRADER_USERNAME), team=team, currency=currency, language=language)
            return trader, password if created_login or not _apply() else None
        balance = Balance.objects.create(type=0, amount=Decimal("0"))
        frozen = Balance.objects.create(type=1, amount=Decimal("0"))
        trader = Trader.objects.create(
            user=user,
            language=language,
            telegram=TRADER_USERNAME,
            boss=None,
            is_boss=True,
            team=team,
            balance_usdt=balance,
            frozen_balance_usdt=frozen,
            currency=currency,
            blocked=False,
            super_blocked=False,
            manual_mode=True,
            credit_limit=Decimal("0"),
        )
        print(f"  + trader {TRADER_USERNAME}")
    else:
        trader.team = team
        trader.currency = currency
        trader.is_boss = True
        trader.manual_mode = True
        trader.blocked = False
        if _apply():
            trader.save(update_fields=["team", "currency", "is_boss", "manual_mode", "blocked"])
        print(f"  ~ trader {TRADER_USERNAME}")

    shown = password if created_login or (not _apply() and user is None) else None
    if not _apply() and User.objects.filter(username__iexact=TRADER_USERNAME).exists() and not TRADER_PASSWORD:
        shown = None
    return trader, shown


def _ensure_appeal(trader: Trader) -> None:
    if not _apply() or not getattr(trader, "pk", None):
        print(f"  + appeal counterparty {TRADER_USERNAME} (dry-run)")
        return
    cp, created = AppealCounterparty.objects.get_or_create(
        role=AppealCounterpartyRole.PROVIDER,
        trader_username=TRADER_USERNAME,
        defaults={"name": TRADER_USERNAME},
    )
    print(f"  {'+' if created else '~'} appeal {cp.name}: uuid={cp.id}")
    print(f"    → в группе трейдера: /init {cp.id}")


def run() -> None:
    print("=" * 60)
    print(f"clownpay setup APPLY={int(_apply())}")
    for name, mdr in RATES:
        print(f"  {name}: {mdr}%")
    print("=" * 60)
    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    currency, _ = Currency.objects.get_or_create(symbol="RUB", defaults={"name": "Russian Ruble"})

    with transaction.atomic():
        trader, password = _ensure_trader(language, currency)
        systems = {name: _ensure_ps(currency, name) for name, _mdr in RATES}
        if getattr(trader, "team", None) is not None:
            for name, mdr in RATES:
                _ensure_rate(trader.team, systems[name], mdr)
        for name in GROUP_BANKS:
            _ensure_group(trader, currency, systems[name], traffic)
        for name in CASCADE_PS:
            _append_cascade(systems[name], trader)
        _ensure_appeal(trader)

    print("\nDone." if _apply() else "\nDry run. Re-run with APPLY=1.")
    if _apply():
        print(f"  login     : {TRADER_USERNAME}")
        if password:
            print(f"  password  : {password}")
        else:
            print("  password  : unchanged")
        print("  groups    : Vasl Bank, Dushanbe City Bank")
        print("  requisites: add live card or phone in the trader cabinet")
        print("  balance   : fund USDT before pay-in, credit limit is 0")
        print("  wallet    : not set")


if os.environ.get("CLOWNPAY_IMPORT") != "1":
    run()
