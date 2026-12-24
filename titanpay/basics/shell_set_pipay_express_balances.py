"""Поставить баланс провайдера pipay в 0 и баланс мерчанта express в −1000.

По умолчанию только показывает текущие суммы. Запись: APPLY=1.
Замороженный остаток не трогает. Если он не 0, запись останавливается,
пока не передан FORCE=1.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_set_pipay_express_balances.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_set_pipay_express_balances.py
"""
from __future__ import annotations

import os
from decimal import Decimal

from django.db import transaction

from basics.models import Trader
from merchant.models import Merchant

PIPAY_TARGET = Decimal("0.00")
EXPRESS_TARGET = Decimal("-1000.00")


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip() == "1"


def _username(name: str, default: str) -> str:
    return (os.environ.get(name) or default).strip() or default


def _amount(balance) -> Decimal:
    if balance is None:
        return Decimal("0.00")
    return Decimal(str(balance.amount or 0)).quantize(Decimal("0.01"))


def run() -> None:
    pipay = _username("PIPAY_USERNAME", "pipay")
    express = _username("EXPRESS_USERNAME", "express")
    apply = _flag("APPLY")
    force = _flag("FORCE")
    trader = Trader.objects.select_related("user", "balance_usdt", "frozen_balance_usdt").filter(
        user__username=pipay
    ).first()
    merchant = Merchant.objects.select_related("user", "balance", "frozen_balance").filter(
        user__username=express
    ).first()
    if trader is None:
        raise SystemExit(f"trader {pipay} not found")
    if merchant is None:
        raise SystemExit(f"merchant {express} not found")
    if trader.balance_usdt is None or merchant.balance is None:
        raise SystemExit("balance row missing")

    pipay_available = _amount(trader.balance_usdt)
    pipay_frozen = _amount(trader.frozen_balance_usdt)
    express_available = _amount(merchant.balance)
    express_frozen = _amount(merchant.frozen_balance)
    print(
        f"pipay available={pipay_available} frozen={pipay_frozen} -> {PIPAY_TARGET}"
    )
    print(
        f"express available={express_available} frozen={express_frozen} -> {EXPRESS_TARGET}"
    )
    if (pipay_frozen != 0 or express_frozen != 0) and not force:
        raise SystemExit("frozen balance is not zero; re-run with FORCE=1 only if that is intended")
    if not apply:
        print("dry-run, nothing written")
        return

    with transaction.atomic():
        trader.balance_usdt.amount = PIPAY_TARGET
        trader.balance_usdt.save(update_fields=["amount"])
        merchant.balance.amount = EXPRESS_TARGET
        merchant.balance.save(update_fields=["amount"])
    trader.balance_usdt.refresh_from_db()
    merchant.balance.refresh_from_db()
    print(
        f"written pipay={_amount(trader.balance_usdt)} express={_amount(merchant.balance)}"
    )


# manage.py shell выполняет файл с __name__ = django.core.management.commands.shell.
if not str(__name__).startswith("basics."):
    run()
