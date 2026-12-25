"""Перевести moonx с тестовой интеграции на прод.

Обнуляет балансы мерчанта moonx и тестового трейдера moonx_test,
затем снимает тестовый каскад и выключает тестовые реквизиты.
Ставку moonx и общий каскад PSB / Uralsib / Gazprombank не меняет.
Заявки не удаляет.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_moonx_go_live.py

  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_moonx_go_live.py
"""
from __future__ import annotations

import os
from decimal import Decimal

from django.db import transaction

from basics.models import Balance, Trader
from basics.shell_disable_moonx_test_requisites import run as disable_test_requisites
from merchant.models import Merchant
from payments.moonx_test_requisites import MOONX_USERNAME, moonx_test_trader_username

ZERO = Decimal("0.00")
MERCHANT_BALANCES = (
    "balance",
    "frozen_balance",
    "balance_kzt",
    "frozen_balance_kzt",
    "balance_kgs",
    "frozen_balance_kgs",
)


def _apply() -> bool:
    return (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}


def _amount(balance) -> Decimal:
    if balance is None:
        return ZERO
    return Decimal(str(balance.amount or 0)).quantize(Decimal("0.01"))


def _zero_balance(balance) -> None:
    if balance is None:
        return
    balance.amount = ZERO
    balance.save(update_fields=["amount"])


def _print_merchant(merchant: Merchant) -> None:
    parts = [f"{name}={_amount(getattr(merchant, name))}" for name in MERCHANT_BALANCES]
    print(f"  merchant {merchant.user.username}: " + " ".join(parts) + f" rolling={merchant.rolling_reserve}")


def _print_trader(trader: Trader | None, name: str) -> None:
    if trader is None:
        print(f"  trader {name}: нет")
        return
    print(
        f"  trader {name}: available={_amount(trader.balance_usdt)} "
        f"frozen={_amount(trader.frozen_balance_usdt)}"
    )


def run() -> None:
    apply = _apply()
    trader_name = moonx_test_trader_username() or "moonx_test"
    print("=" * 60)
    print(f"moonx go live APPLY={int(apply)} trader={trader_name}")
    print("=" * 60)

    merchant = (
        Merchant.objects.filter(user__username__iexact=MOONX_USERNAME)
        .select_related("user", *MERCHANT_BALANCES)
        .first()
    )
    if merchant is None:
        raise SystemExit("ERROR: мерчант moonx не найден")

    trader = (
        Trader.objects.filter(user__username__iexact=trader_name)
        .select_related("user", "balance_usdt", "frozen_balance_usdt")
        .first()
    )
    _print_merchant(merchant)
    _print_trader(trader, trader_name)

    disable_test_requisites()
    if not apply:
        print("DRY-RUN — APPLY=1 обнулит балансы и выключит тестовые реквизиты")
        print("DONE")
        return

    with transaction.atomic():
        locked = Merchant.objects.select_for_update().get(pk=merchant.pk)
        for name in MERCHANT_BALANCES:
            balance = getattr(locked, name)
            if balance is None:
                continue
            Balance.objects.select_for_update().get(pk=balance.pk)
            _zero_balance(balance)
        locked.rolling_reserve = ZERO
        locked.save(update_fields=["rolling_reserve"])
        if trader is not None:
            locked_trader = Trader.objects.select_for_update().get(pk=trader.pk)
            for balance in (locked_trader.balance_usdt, locked_trader.frozen_balance_usdt):
                if balance is None:
                    continue
                Balance.objects.select_for_update().get(pk=balance.pk)
                _zero_balance(balance)

    merchant.refresh_from_db()
    for name in MERCHANT_BALANCES:
        balance = getattr(merchant, name)
        if balance is not None:
            balance.refresh_from_db()
    if trader is not None:
        trader.refresh_from_db()
        if trader.balance_usdt is not None:
            trader.balance_usdt.refresh_from_db()
        if trader.frozen_balance_usdt is not None:
            trader.frozen_balance_usdt.refresh_from_db()
    _print_merchant(merchant)
    _print_trader(trader, trader_name)
    print("DONE")


if not str(__name__).startswith("basics."):
    run()
