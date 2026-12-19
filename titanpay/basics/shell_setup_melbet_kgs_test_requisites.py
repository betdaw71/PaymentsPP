"""Тестовые реквизиты локального KGS для melbet и melbet_test.

Трейдер melbet_kgs_test не входит в PSP. В каскаде он не первый:
сначала prisma1 → payplat1 → patriot_local_kgs. Если провайдеры не отдали
реквизит, заявка melbet / melbet_test падает на эти тестовые карты, телефоны и QR.
Другие мерчанты этот трейдер не получают.

Не трогает живые команды и виртуальные группы провайдеров.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_melbet_kgs_test_requisites.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_melbet_kgs_test_requisites.py

Выключить выдачу тестовых реквизитов: MELBET_KGS_TEST_TRADER_USERNAME= в .env и перезапуск app.
"""
from __future__ import annotations

import os
from decimal import Decimal

from django.contrib.auth.models import User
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
from merchant.kzt_settlement import C2C_KGS_PS_NAME, KGS_PS_NAME, PHONE_KGS_PS_NAME
from merchant.models import Merchant, MerchantSolution

APPLY = os.environ.get("APPLY", "0").strip().lower() in ("1", "true", "yes")
TEAM_NAME = "Melbet KGS Test"
TRADER_USERNAME = "melbet_kgs_test"
DEFAULT_PASSWORD = os.environ.get("PASSWORD", "MelbetKgs_Test_2026!").strip() or "MelbetKgs_Test_2026!"
USDT_BALANCE = Decimal(os.environ.get("USDT_BALANCE", "100000") or "100000")
MDR_IN = Decimal("0")
MDR_OUT = Decimal("0")
BANK = "MBank"

# По три реквизита на метод, чтобы параллельные тестовые заявки одной суммы не блокировали друг друга.
SLOTS = {
    C2C_KGS_PS_NAME: [
        {"card": "5599000000010001", "phone": "", "qr": "", "deposit": "99600000000000001001", "owner": "Test KGS Card"},
        {"card": "5599000000010002", "phone": "", "qr": "", "deposit": "99600000000000001002", "owner": "Test KGS Card"},
        {"card": "5599000000010003", "phone": "", "qr": "", "deposit": "99600000000000001003", "owner": "Test KGS Card"},
    ],
    PHONE_KGS_PS_NAME: [
        {"card": "5599000000020001", "phone": "+996555010001", "qr": "", "deposit": "99600000000000002001", "owner": "Test KGS Phone"},
        {"card": "5599000000020002", "phone": "+996555010002", "qr": "", "deposit": "99600000000000002002", "owner": "Test KGS Phone"},
        {"card": "5599000000020003", "phone": "+996555010003", "qr": "", "deposit": "99600000000000002003", "owner": "Test KGS Phone"},
    ],
    KGS_PS_NAME: [
        {
            "card": "5599000000030001",
            "phone": "+996555010011",
            "qr": "TEST-KGS-ELQR-MELBET-1",
            "deposit": "99600000000000003001",
            "owner": "Test KGS QR",
        },
        {
            "card": "5599000000030002",
            "phone": "+996555010012",
            "qr": "TEST-KGS-ELQR-MELBET-2",
            "deposit": "99600000000000003002",
            "owner": "Test KGS QR",
        },
        {
            "card": "5599000000030003",
            "phone": "+996555010013",
            "qr": "TEST-KGS-ELQR-MELBET-3",
            "deposit": "99600000000000003003",
            "owner": "Test KGS QR",
        },
    ],
}


def _payment_systems(currency: Currency) -> list[PaymentSystem]:
    found = []
    for name in (C2C_KGS_PS_NAME, PHONE_KGS_PS_NAME, KGS_PS_NAME):
        ps = PaymentSystem.objects.filter(name=name, currency=currency).first()
        if ps is None:
            print(f"ERROR: PaymentSystem {name} нет — сначала shell_setup_melbet_kgs_payplat.py")
            return []
        found.append(ps)
        print(f"  ~ PS {name}")
    return found


def _print_merchants(payment_systems: list[PaymentSystem]) -> list[TrafficType]:
    traffics: list[TrafficType] = []
    for uname in ("melbet", "melbet_test"):
        merchant = Merchant.objects.filter(user__username=uname).first()
        if merchant is None:
            print(f"  ! мерчант {uname} не найден")
            continue
        for ps in payment_systems:
            rows = list(
                MerchantSolution.objects.filter(merchant=merchant, payment_system=ps).select_related("traffic")
            )
            if not rows:
                print(f"  ! {uname} нет MerchantSolution {ps.name}")
                continue
            for row in rows:
                print(
                    f"  ~ {uname} {ps.name} solution status={row.status} "
                    f"traffic={row.traffic.name if row.traffic_id else '-'}"
                )
                if row.traffic_id and row.traffic not in traffics:
                    traffics.append(row.traffic)
    return traffics


def _taken(model_field: str, value: str, group: PaymentDetailsGroup | None):
    if not value:
        return None
    qs = PaymentDetails.objects.filter(**{model_field: value}, status=1)
    if group is not None and group.pk:
        qs = qs.exclude(group=group)
    return qs.select_related("group__trader__user").first()


def _ensure_detail(group: PaymentDetailsGroup, slot: dict) -> None:
    card = slot["card"]
    existing = PaymentDetails.objects.filter(group=group, card_number=card).first()
    for field, value in (("card_number", card), ("phone", slot["phone"]), ("deposit_number", slot["deposit"])):
        other = _taken(field, value, group if existing is None else group)
        if other is not None and (existing is None or other.pk != existing.pk):
            owner = ""
            if other.group_id and other.group and other.group.trader_id and other.group.trader.user_id:
                owner = other.group.trader.user.username
            print(f"    ! {field}={value} уже занят трейдером {owner or other.pk} — слот пропущен")
            return
    payload = {
        "status": 1,
        "amount": Decimal("999999"),
        "card_number": card,
        "phone": slot["phone"] or None,
        "qr_payload": slot["qr"] or None,
        "bank_name": BANK,
        "deposit_number": slot["deposit"],
        "sberpay_enabled": False,
        "sbp_enabled": False,
    }
    if existing is None:
        if not APPLY:
            print(f"    + detail card=*{card[-4:]} phone={slot['phone'] or '-'} qr={slot['qr'] or '-'}")
            return
        PaymentDetails.objects.create(group=group, **payload)
        print(f"    + detail card=*{card[-4:]} phone={slot['phone'] or '-'} qr={slot['qr'] or '-'}")
        return
    if not APPLY:
        print(f"    ~ detail {existing.id} card=*{card[-4:]}")
        return
    for key, value in payload.items():
        setattr(existing, key, value)
    existing.save()
    print(f"    ~ detail {existing.id} card=*{card[-4:]}")


def _ensure_group(trader: Trader, currency: Currency, ps: PaymentSystem, traffics: list[TrafficType]) -> None:
    slots = SLOTS[ps.name]
    owner = slots[0]["owner"]
    group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps, currency=currency).first()
    fields = dict(
        owner=owner,
        status=1,
        amount=Decimal("999999"),
        in_active=True,
        out_active=False,
        min_amount_in=Decimal("0"),
        max_amount_in=Decimal("999999999"),
        min_amount_out=Decimal("100"),
        max_amount_out=Decimal("5000000"),
        amount_diff=Decimal("0"),
        deal_interval_sec=0,
        work_type="by_card",
        deposit_number_on=False,
        auto_live=timezone.now(),
        current_volume=Decimal("0"),
        current_out_volume=Decimal("0"),
        limit_per_period=Decimal("999999999"),
    )
    if group is None:
        if not APPLY:
            print(f"  + group {ps.name}")
        else:
            group = PaymentDetailsGroup.objects.create(
                trader=trader,
                currency=currency,
                payment_system=ps,
                **fields,
            )
            print(f"  + group {ps.name} {group.id}")
    else:
        if APPLY:
            for key, value in fields.items():
                setattr(group, key, value)
            group.save()
        print(f"  ~ group {ps.name} {group.id}")
    if group is None:
        for slot in slots:
            print(
                f"    + detail card=*{slot['card'][-4:]} phone={slot['phone'] or '-'} qr={slot['qr'] or '-'}"
            )
        return
    if APPLY:
        for traffic in traffics:
            group.allowed_traffic.add(traffic)
    for slot in slots:
        _ensure_detail(group, slot)


def run() -> None:
    print(f"=== melbet KGS test requisites {TRADER_USERNAME} APPLY={int(APPLY)} ===")
    currency = Currency.objects.filter(symbol="KGS").first()
    if currency is None:
        print("ERROR: Currency KGS нет — сначала shell_setup_melbet_kgs_payplat.py")
        return
    payment_systems = _payment_systems(currency)
    if not payment_systems:
        return
    traffics = _print_merchants(payment_systems)
    standard = TrafficType.objects.filter(name="Standard").first()
    if standard is None and APPLY:
        standard = TrafficType.objects.create(name="Standard", risk_level=0)
        print("  + traffic Standard")
    elif standard is None:
        print("  + traffic Standard")
    if standard is not None and standard not in traffics:
        traffics.append(standard)
    if not APPLY:
        print("dry-run. APPLY=1 создаст трейдера, группы и тестовые реквизиты.")

    lang = Language.objects.order_by("id").first()
    team = TraderTeam.objects.filter(name=TEAM_NAME).first()
    if team is None:
        if APPLY:
            team = TraderTeam.objects.create(name=TEAM_NAME, rate_in=MDR_IN, rate_out=MDR_OUT)
            print(f"  + team {TEAM_NAME}")
        else:
            print(f"  + team {TEAM_NAME}")
    else:
        print(f"  ~ team {TEAM_NAME}")
    if team is not None and APPLY:
        for ps in payment_systems:
            rate, created = TraderTeamRates.objects.get_or_create(
                team=team,
                payment_system=ps,
                defaults={"mdr_in": MDR_IN, "mdr_out": MDR_OUT},
            )
            if not created and (rate.mdr_in != MDR_IN or rate.mdr_out != MDR_OUT):
                rate.mdr_in = MDR_IN
                rate.mdr_out = MDR_OUT
                rate.save(update_fields=["mdr_in", "mdr_out"])
            print(f"  {'+' if created else '~'} rates {ps.name} mdr_in={MDR_IN}")

    user = User.objects.filter(username=TRADER_USERNAME).first()
    created_user = False
    if user is None:
        if APPLY:
            user = User.objects.create_user(
                username=TRADER_USERNAME,
                email="melbet-kgs-test@example.local",
                password=DEFAULT_PASSWORD,
                first_name="Melbet KGS Test",
            )
            created_user = True
            print(f"  + user {TRADER_USERNAME}")
        else:
            print(f"  + user {TRADER_USERNAME}")
    else:
        print(f"  ~ user {TRADER_USERNAME}")

    trader = Trader.objects.filter(user=user).first() if user is not None else None
    if trader is None:
        if not APPLY or user is None or team is None:
            print(f"  + trader {TRADER_USERNAME} balance={USDT_BALANCE} manual_mode=1")
        else:
            trader = Trader.objects.create(
                user=user,
                team=team,
                currency=currency,
                language=lang,
                balance_usdt=Balance.objects.create(type=0, amount=USDT_BALANCE),
                frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
                is_boss=True,
                blocked=False,
                manual_mode=True,
                phone="+996555010000",
            )
            print(f"  + trader {TRADER_USERNAME} balance={USDT_BALANCE}")
    else:
        if APPLY:
            trader.team = team
            trader.currency = currency
            trader.blocked = False
            trader.manual_mode = True
            trader.save(update_fields=["team", "currency", "blocked", "manual_mode"])
            if trader.balance_usdt_id is None:
                trader.balance_usdt = Balance.objects.create(type=0, amount=USDT_BALANCE)
                trader.save(update_fields=["balance_usdt"])
            elif trader.balance_usdt.amount < USDT_BALANCE:
                trader.balance_usdt.amount = USDT_BALANCE
                trader.balance_usdt.save(update_fields=["amount"])
            print(f"  ~ trader {TRADER_USERNAME} balance={trader.balance_usdt.amount}")
        else:
            print(f"  ~ trader {TRADER_USERNAME}")

    if trader is None and APPLY:
        print("ERROR: трейдер не создан")
        return
    for ps in payment_systems:
        if trader is None:
            print(f"  + group {ps.name}")
            for slot in SLOTS[ps.name]:
                print(
                    f"    + detail card=*{slot['card'][-4:]} phone={slot['phone'] or '-'} qr={slot['qr'] or '-'}"
                )
            continue
        _ensure_group(trader, currency, ps, traffics)

    print("\nКаскад для melbet и melbet_test не меняется:")
    print("  prisma1 → payplat1 → patriot_local_kgs")
    print("  если реквизита нет — тестовый трейдер", TRADER_USERNAME)
    print("Карта C2CKGS *0001–*0003, телефон +996555010001–03, QR TEST-KGS-ELQR-MELBET-1..3")
    print("Другие мерчанты эти реквизиты не получают.")
    if APPLY and created_user:
        print(f"Пароль нового ЛК: {DEFAULT_PASSWORD}")
    print("DONE")


run()
