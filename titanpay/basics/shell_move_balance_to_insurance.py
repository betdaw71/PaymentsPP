"""Перенос рабочего USDT трейдера на страховой депозит команды.

Рабочий balance_usdt уменьшается, TraderTeam.insurance_deposit растёт на ту же сумму.
Суммарный пассив кассы (working + insurance) не меняется.

Просмотр:
  docker compose exec -T app \\
    python manage.py shell < titanpay/basics/shell_move_balance_to_insurance.py

Перенести 300$ у cryptohub:
  APPLY=1 docker compose exec -T -e APPLY -e TRADER=cryptohub -e AMOUNT=300 app \\
    python manage.py shell < titanpay/basics/shell_move_balance_to_insurance.py

Другой логин / сумма: TRADER=… AMOUNT=…
"""
from __future__ import annotations

import os
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.core.exceptions import ValidationError

from basics.models import Balance, Trader, TraderTeam


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(Decimal("0.01"))


def _apply() -> bool:
    return (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}


def _username() -> str:
    return (os.environ.get("TRADER") or "cryptohub").strip()


def _amount() -> Decimal:
    raw = (os.environ.get("AMOUNT") or "300").strip() or "300"
    try:
        value = Decimal(raw)
    except (InvalidOperation, TypeError) as exc:
        raise SystemExit(f"bad AMOUNT={raw!r}") from exc
    value = value.quantize(Decimal("0.01"))
    if value <= 0:
        raise SystemExit(f"AMOUNT must be > 0, got {value}")
    return value


def run() -> None:
    username = _username()
    amount = _amount()
    apply = _apply()
    print(f"TRADER={username} AMOUNT={amount} APPLY={int(apply)}")

    trader = (
        Trader.objects.select_related("user", "team", "balance_usdt")
        .filter(user__username__iexact=username)
        .first()
    )
    if trader is None:
        raise SystemExit(f"NOT FOUND trader {username}")
    if trader.balance_usdt_id is None:
        raise SystemExit(f"{username}: no balance_usdt")
    if trader.team_id is None:
        raise SystemExit(f"{username}: no team")

    working = _money(trader.balance_usdt.amount)
    insurance = _money(trader.team.insurance_deposit)
    print(
        f"  before: team={trader.team.name} working_usdt={working} "
        f"insurance={insurance} total={working + insurance}"
    )
    print(
        f"  after:  working_usdt={working - amount} "
        f"insurance={insurance + amount} total={working + insurance}"
    )

    if working < amount:
        raise SystemExit(
            f"NOT ENOUGH: working_usdt={working} < AMOUNT={amount}"
        )

    if not apply:
        print("DRY-RUN — set APPLY=1 to move working USDT onto insurance_deposit")
        return

    with transaction.atomic():
        bal = Balance.objects.select_for_update().get(pk=trader.balance_usdt_id)
        team = TraderTeam.objects.select_for_update().get(pk=trader.team_id)
        before_working = _money(bal.amount)
        before_insurance = _money(team.insurance_deposit)
        if before_working < amount:
            raise SystemExit(
                f"NOT ENOUGH under lock: working_usdt={before_working} < AMOUNT={amount}"
            )

        chain = Balance.objects.select_for_update().filter(type=3).first()
        if chain is not None:
            from trade.models import Transaction, TransactionType

            tx_type = (
                TransactionType.objects.filter(name="Charge").first()
                or TransactionType.objects.filter(name="Transfer").first()
                or TransactionType.objects.filter(name="Deposit").first()
            )
            try:
                Transaction.create(
                    _from=bal,
                    _to=chain,
                    value=amount,
                    _transaction_type=tx_type,
                    _comment=f"Move to team insurance deposit ({username})",
                )
            except ValidationError as exc:
                raise SystemExit(f"transfer failed: {exc}") from exc
            bal.refresh_from_db()
        else:
            bal.amount = before_working - amount
            bal.save(update_fields=["amount"])
            print("  ! no Balance type=3 — debit working without Transaction row")

        team.insurance_deposit = before_insurance + amount
        team.save(update_fields=["insurance_deposit"])

        print(
            f"  MOVED {amount}: working {before_working} -> {_money(bal.amount)}; "
            f"insurance {before_insurance} -> {_money(team.insurance_deposit)}"
        )


if not str(__name__).startswith("basics."):
    run()
