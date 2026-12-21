"""Тестовые реквизиты moonx: PSB, Uralsib, Gazprombank.

Создаёт трейдера moonx_test, по три таджикских реквизита на метод
и каскад только для мерчанта moonx. Общий каскад этих методов не трогает.
Другие мерчанты реквизиты moonx_test не получают.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_setup_moonx_test_requisites.py

  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_setup_moonx_test_requisites.py

Выключить выдачу: MOONX_TEST_TRADER_USERNAME= в .env и перезапуск app.
Ставку moonx 6.5% и лимиты 100000–150000 скрипт не меняет.
"""
from __future__ import annotations

import os
import secrets
import string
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
from merchant.models import Merchant, MerchantSolution
from payments.models import RoutingCascade, RoutingCascadeSlot
from payments.moonx_test_requisites import MOONX_USERNAME

TRADER_USERNAME = (os.environ.get("MOONX_TEST_TRADER") or "moonx_test").strip() or "moonx_test"
TEAM_NAME = "Moonx Test"
TRADER_MDR = Decimal(os.environ.get("MOONX_TEST_TRADER_MDR", "5") or "5")
BALANCE_USDT = Decimal(os.environ.get("MOONX_TEST_BALANCE_USDT", "50000") or "50000")
BANK_NAME = "Vasl Bank"
PS_NAMES = ("PSB", "Uralsib", "Gazprombank")

# По три реквизита, чтобы параллельные заявки одной суммы не занимали единственный телефон.
SLOTS = {
    "PSB": (
        {"phone": "+992900000101", "card": "2200000000000101", "deposit": "99200000000000000101"},
        {"phone": "+992900000102", "card": "2200000000000102", "deposit": "99200000000000000102"},
        {"phone": "+992900000103", "card": "2200000000000103", "deposit": "99200000000000000103"},
    ),
    "Uralsib": (
        {"phone": "+992900000201", "card": "2200000000000201", "deposit": "99200000000000000201"},
        {"phone": "+992900000202", "card": "2200000000000202", "deposit": "99200000000000000202"},
        {"phone": "+992900000203", "card": "2200000000000203", "deposit": "99200000000000000203"},
    ),
    "Gazprombank": (
        {"phone": "+992900000301", "card": "2200000000000301", "deposit": "99200000000000000301"},
        {"phone": "+992900000302", "card": "2200000000000302", "deposit": "99200000000000000302"},
        {"phone": "+992900000303", "card": "2200000000000303", "deposit": "99200000000000000303"},
    ),
}


def _apply() -> bool:
    return (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}


def _password() -> str:
    raw = (os.environ.get("MOONX_TEST_PASSWORD") or "").strip()
    if raw:
        return raw
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(16))


def _merchant() -> Merchant:
    merchant = (
        Merchant.objects.filter(user__username__iexact=MOONX_USERNAME)
        .select_related("user")
        .first()
    )
    if merchant is None:
        raise SystemExit("ERROR: мерчант moonx не найден — сначала shell_setup_moonx.py")
    return merchant


def _systems(currency: Currency) -> list[PaymentSystem]:
    systems = []
    for name in PS_NAMES:
        ps = PaymentSystem.objects.filter(name=name, currency=currency).first()
        if ps is None:
            raise SystemExit(f"ERROR: PaymentSystem {name} RUB не найден")
        systems.append(ps)
    return systems


def _print_moonx_solutions(merchant: Merchant, systems: list[PaymentSystem]) -> None:
    for ps in systems:
        rows = MerchantSolution.objects.filter(merchant=merchant, payment_system=ps, status=1)
        if not rows:
            print(f"  ! moonx {ps.name}: нет активного MerchantSolution")
            continue
        for row in rows:
            print(
                f"  moonx {ps.name} mdr_in={row.mdr_in}% "
                f"limits {row.min_limit_in}–{row.max_limit_in} traffic={row.traffic.name}"
            )


def _ensure_trader(language: Language, currency: Currency) -> tuple[Trader | None, str]:
    password = _password()
    created = False
    user = User.objects.filter(username__iexact=TRADER_USERNAME).first()
    if user is None:
        if not _apply():
            print(f"  + user {TRADER_USERNAME}")
            return None, password
        user = User.objects.create_user(
            username=TRADER_USERNAME,
            email=f"{TRADER_USERNAME}@trader.local",
            password=password,
            first_name="Moonx Test",
        )
        created = True
        print(f"  + user {TRADER_USERNAME}")
    else:
        print(f"  ~ user {TRADER_USERNAME}")

    team = TraderTeam.objects.filter(name=TEAM_NAME).first()
    if team is None:
        if _apply():
            team = TraderTeam.objects.create(name=TEAM_NAME, rate_in=TRADER_MDR, rate_out=TRADER_MDR)
            print(f"  + team {TEAM_NAME}")
        else:
            print(f"  + team {TEAM_NAME}")
    else:
        print(f"  ~ team {TEAM_NAME}")

    trader = Trader.objects.filter(user=user).first()
    if trader is None:
        if not _apply() or team is None:
            print(f"  + trader {TRADER_USERNAME} balance={BALANCE_USDT}")
            return None, password if created or not _apply() else ""
        trader = Trader.objects.create(
            user=user,
            language=language,
            team=team,
            currency=currency,
            balance_usdt=Balance.objects.create(type=0, amount=BALANCE_USDT),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            is_boss=True,
            blocked=False,
            manual_mode=True,
        )
        print(f"  + trader {TRADER_USERNAME} balance={BALANCE_USDT}")
    elif _apply():
        trader.team = team
        trader.currency = currency
        trader.blocked = False
        trader.manual_mode = True
        trader.save(update_fields=["team", "currency", "blocked", "manual_mode"])
        if trader.balance_usdt_id is None:
            trader.balance_usdt = Balance.objects.create(type=0, amount=BALANCE_USDT)
            trader.save(update_fields=["balance_usdt"])
        elif trader.balance_usdt.amount < BALANCE_USDT:
            trader.balance_usdt.amount = BALANCE_USDT
            trader.balance_usdt.save(update_fields=["amount"])
        print(f"  ~ trader {TRADER_USERNAME} balance={trader.balance_usdt.amount}")
    else:
        print(f"  ~ trader {TRADER_USERNAME}")
    return trader, password if created else ""


def _ensure_rates(team: TraderTeam | None, systems: list[PaymentSystem]) -> None:
    for ps in systems:
        if not _apply() or team is None or not getattr(team, "pk", None):
            print(f"  ~ rate {ps.name} {TRADER_MDR}%")
            continue
        rate, created = TraderTeamRates.objects.get_or_create(
            team=team,
            payment_system=ps,
            defaults={"mdr_in": TRADER_MDR, "mdr_out": TRADER_MDR},
        )
        if rate.mdr_in != TRADER_MDR or rate.mdr_out != TRADER_MDR:
            rate.mdr_in = TRADER_MDR
            rate.mdr_out = TRADER_MDR
            rate.save(update_fields=["mdr_in", "mdr_out"])
        print(f"  {'+' if created else '~'} rate {ps.name} {TRADER_MDR}%")


def _ensure_group(trader: Trader, currency: Currency, ps: PaymentSystem, traffic: TrafficType) -> None:
    owner = f"Moonx Test {ps.name}"
    fields = dict(
        owner=owner,
        status=1,
        amount=Decimal("999999999"),
        in_active=True,
        out_active=False,
        min_amount_in=Decimal("0"),
        max_amount_in=Decimal("150000"),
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
        transgran_geo="TJS",
        bank_name=BANK_NAME,
    )
    group = PaymentDetailsGroup.objects.filter(
        trader=trader,
        payment_system=ps,
        currency=currency,
        owner=owner,
    ).first()
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            trader=trader,
            currency=currency,
            payment_system=ps,
            **fields,
        )
        print(f"  + group {ps.name} {group.id}")
    else:
        for key, value in fields.items():
            setattr(group, key, value)
        group.save()
        print(f"  ~ group {ps.name} {group.id}")
    group.allowed_traffic.add(traffic)

    for slot in SLOTS[ps.name]:
        detail = PaymentDetails.objects.filter(group=group, phone=slot["phone"]).first()
        values = dict(
            status=1,
            amount=Decimal("999999999"),
            card_number=slot["card"],
            phone=slot["phone"],
            deposit_number=slot["deposit"],
            bank_name=BANK_NAME,
            transgran=True,
            transgran_geo="TJS",
            sberpay_enabled=False,
            sbp_enabled=False,
        )
        if detail is None:
            PaymentDetails.objects.create(group=group, **values)
            print(f"    + {ps.name} phone={slot['phone']} card=*{slot['card'][-4:]}")
        else:
            for key, value in values.items():
                setattr(detail, key, value)
            detail.save()
            print(f"    ~ {ps.name} phone={slot['phone']} card=*{slot['card'][-4:]}")


def _pin_moonx_cascade(merchant: Merchant, trader: Trader, systems: list[PaymentSystem]) -> None:
    for ps in systems:
        cascade, created = RoutingCascade.objects.get_or_create(payment_system=ps, merchant=merchant)
        slots = list(cascade.slots.select_related("trader__user").order_by("position"))
        only_test = len(slots) == 1 and slots[0].trader_id == trader.id
        if only_test:
            print(f"  ~ cascade moonx/{ps.name}: {TRADER_USERNAME}")
            continue
        names = [
            slot.trader.user.username if slot.trader_id and slot.trader and slot.trader.user_id else str(slot.team_id)
            for slot in slots
        ]
        cascade.slots.all().delete()
        RoutingCascadeSlot.objects.create(cascade=cascade, trader=trader, position=0)
        print(f"  {'+' if created else '~'} cascade moonx/{ps.name}: {names or 'empty'} → {TRADER_USERNAME}")


def run() -> None:
    apply = _apply()
    print("=" * 60)
    print(f"moonx test requisites APPLY={int(apply)} trader={TRADER_USERNAME}")
    print("=" * 60)
    merchant = _merchant()
    currency = Currency.objects.filter(symbol="RUB").first()
    if currency is None:
        raise SystemExit("ERROR: Currency RUB не найден")
    systems = _systems(currency)
    _print_moonx_solutions(merchant, systems)
    traffic = TrafficType.objects.filter(name="Standard").first()
    if traffic is None:
        if apply:
            traffic = TrafficType.objects.create(name="Standard", risk_level=0)
            print("  + traffic Standard")
        else:
            print("  + traffic Standard")
    language = Language.objects.order_by("id").first()
    if language is None and apply:
        language = Language.objects.create(name="English")

    if not apply:
        print("DRY-RUN — APPLY=1 создаст тестовые реквизиты и каскад только для moonx")
        for name in PS_NAMES:
            for slot in SLOTS[name]:
                print(f"  {name} {slot['phone']} card=*{slot['card'][-4:]}")
        print("DONE")
        return

    with transaction.atomic():
        trader, password = _ensure_trader(language, currency)
        if trader is None or trader.team_id is None:
            raise SystemExit("ERROR: трейдер moonx_test не создан")
        _ensure_rates(trader.team, systems)
        group_traffic = traffic
        solution = MerchantSolution.objects.filter(merchant=merchant, status=1).select_related("traffic").first()
        if solution is not None and solution.traffic_id:
            group_traffic = solution.traffic
        for ps in systems:
            _ensure_group(trader, currency, ps, group_traffic)
        _pin_moonx_cascade(merchant, trader, systems)

    print("moonx PSB / Uralsib / Gazprombank → тестовые реквизиты moonx_test, гео TJS, банк Vasl Bank")
    print("Общий каскад этих методов не изменён.")
    if password:
        print(f"Пароль нового ЛК {TRADER_USERNAME}: {password}")
    print("DONE")


if not str(__name__).startswith("basics."):
    run()
