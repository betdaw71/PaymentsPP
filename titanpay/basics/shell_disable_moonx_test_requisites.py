"""Выключить тестовые реквизиты moonx на PSB, Uralsib и Gazprombank.

Снимает каскад мерчанта moonx и гасит группы и реквизиты moonx_test.
Общий каскад этих методов не трогает. Ставку moonx 6.5% не меняет.
После этого moonx снова идёт на живые реквизиты общего каскада.

Включить обратно: shell_setup_moonx_test_requisites.py с APPLY=1.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_disable_moonx_test_requisites.py

  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_disable_moonx_test_requisites.py
"""
from __future__ import annotations

import os

from django.db import transaction

from basics.models import PaymentDetails, PaymentDetailsGroup, PaymentSystem, Trader
from merchant.models import Merchant
from payments.models import RoutingCascade
from payments.moonx_test_requisites import MOONX_USERNAME, moonx_test_trader_username

PS_NAMES = ("PSB", "Uralsib", "Gazprombank")


def _apply() -> bool:
    return (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}


def run() -> None:
    apply = _apply()
    trader_name = moonx_test_trader_username() or "moonx_test"
    print("=" * 60)
    print(f"disable moonx test requisites APPLY={int(apply)} trader={trader_name}")
    print("=" * 60)

    merchant = (
        Merchant.objects.filter(user__username__iexact=MOONX_USERNAME)
        .select_related("user")
        .first()
    )
    if merchant is None:
        raise SystemExit("ERROR: мерчант moonx не найден")

    systems = list(PaymentSystem.objects.filter(name__in=PS_NAMES, currency__symbol="RUB"))
    if len(systems) != len(PS_NAMES):
        found = {ps.name for ps in systems}
        missing = [name for name in PS_NAMES if name not in found]
        raise SystemExit("ERROR: нет PaymentSystem " + ", ".join(missing))

    cascades = list(
        RoutingCascade.objects.filter(merchant=merchant, payment_system__in=systems)
        .select_related("payment_system")
        .prefetch_related("slots__trader__user")
    )
    if not cascades:
        print("  cascade moonx: нет")
    for cascade in cascades:
        names = [
            slot.trader.user.username if slot.trader_id and slot.trader and slot.trader.user_id else str(slot.team_id)
            for slot in cascade.slots.all()
        ]
        print(f"  cascade moonx/{cascade.payment_system.name}: {names or 'empty'}")

    trader = (
        Trader.objects.filter(user__username__iexact=trader_name)
        .select_related("user")
        .first()
    )
    groups = []
    details = PaymentDetails.objects.none()
    if trader is None:
        print(f"  trader {trader_name}: нет")
    else:
        groups = list(
            PaymentDetailsGroup.objects.filter(trader=trader, payment_system__in=systems)
            .select_related("payment_system")
        )
        details = PaymentDetails.objects.filter(group__in=groups)
        for group in groups:
            active = details.filter(group=group, status=1).count()
            print(
                f"  group {group.payment_system.name} status={group.status} "
                f"in_active={int(group.in_active)} active_details={active}"
            )

    if not apply:
        print("DRY-RUN — APPLY=1 снимет каскад moonx и выключит тестовые реквизиты")
        print("DONE")
        return

    with transaction.atomic():
        removed = RoutingCascade.objects.filter(merchant=merchant, payment_system__in=systems).delete()
        print(f"  - cascade moonx removed={removed[0]}")
        if groups:
            PaymentDetailsGroup.objects.filter(id__in=[group.id for group in groups]).update(
                status=0,
                in_active=False,
            )
            details.update(status=0)
            print(f"  - groups off={len(groups)} details off={details.count()}")

    print("moonx снова на общем каскаде PSB / Uralsib / Gazprombank")
    print("DONE")


if not str(__name__).startswith("basics."):
    run()
