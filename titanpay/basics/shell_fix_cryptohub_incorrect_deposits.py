"""Разобрать зачисления cryptohub по старому кошельку TS5….

Легитимное пополнение одно: 500 USDT
  tx e8b016530b08b0b1767c12e3d539d868ead962d09f9ab3fae87ec615ed40c59a
  2026-12-19 01:31:54 MSK, from TW6XVMsjustizg3iSFPR7g8hMYHRKME2Gs
Из них 300 USDT уже переносились на страховой депозит команды.
Остальные credited CryptoDepositCredit по TS5… считаются некорректными.

По умолчанию только печать. Сторно:
  APPLY=1 docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_fix_cryptohub_incorrect_deposits.py

Не трогает страховой депозит и новый кошелёк TMYS….
"""
from __future__ import annotations

import os
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from basics.models import Balance, Trader
from trade.models import CryptoDepositCredit, Transaction, TransactionType, WatchedDepositWallet

USERNAME = "cryptohub"
OLD_ADDR = "TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d"
KEEP_TX = "e8b016530b08b0b1767c12e3d539d868ead962d09f9ab3fae87ec615ed40c59a"
KEEP_AMOUNT = Decimal("500.00")
INSURANCE_MOVED = Decimal("300.00")


def _apply() -> bool:
    return (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(Decimal("0.01"))


def _credits(wallet):
    return list(
        CryptoDepositCredit.objects.filter(wallet=wallet).order_by("block_at", "created_at")
    )


def run() -> None:
    apply = _apply()
    print("=" * 60)
    print(f"cryptohub incorrect deposits APPLY={int(apply)}")
    print("=" * 60)

    trader = (
        Trader.objects.filter(user__username__iexact=USERNAME)
        .select_related("user", "balance_usdt", "frozen_balance_usdt", "team")
        .first()
    )
    if trader is None:
        raise SystemExit(f"ERROR: trader {USERNAME} not found")
    if trader.balance_usdt_id is None:
        raise SystemExit(f"ERROR: trader {USERNAME} has no USDT balance")

    working = _money(trader.balance_usdt.amount)
    frozen = _money(trader.frozen_balance_usdt.amount) if trader.frozen_balance_usdt_id else Decimal("0.00")
    insurance = _money(trader.team.insurance_deposit) if trader.team_id else Decimal("0.00")
    print(f"working={working} frozen={frozen} insurance={insurance} total={working + frozen + insurance}")
    print(f"expected keep deposit={KEEP_AMOUNT} insurance moved={INSURANCE_MOVED}")

    wallet = WatchedDepositWallet.objects.filter(address_public=OLD_ADDR).first()
    if wallet is None:
        print(f"old wallet {OLD_ADDR} row missing — нечего сторнировать")
        print("DONE")
        return

    rows = _credits(wallet)
    keep = [row for row in rows if row.tx_id.lower() == KEEP_TX]
    bad = [row for row in rows if row.credited and row.tx_id.lower() != KEEP_TX]
    already = [row for row in rows if (row.note or "").startswith("reversed")]

    print(f"credits on {OLD_ADDR}: {len(rows)}")
    if keep:
        row = keep[0]
        print(f"  KEEP {row.amount} credited={row.credited} note={row.note} tx={row.tx_id}")
        if _money(row.amount) != KEEP_AMOUNT:
            print(f"  ! keep tx amount {row.amount} != {KEEP_AMOUNT}")
        if not row.credited:
            print("  ! legitimate 500 USDT is not credited")
    else:
        print(f"  ! legitimate tx {KEEP_TX} is not in CryptoDepositCredit")

    reverse_total = sum((_money(row.amount) for row in bad), Decimal("0.00"))
    print(f"incorrect credited: {len(bad)} sum={reverse_total}")
    for row in bad:
        print(
            f"  BAD {row.amount} from={row.from_address} block={row.block_at} "
            f"note={row.note} tx={row.tx_id}"
        )
    if already:
        print(f"already reversed: {len(already)}")

    print(f"working after reverse would be {working - reverse_total}")
    if working < reverse_total:
        print(f"  ! working {working} < reverse {reverse_total} — APPLY stops")

    if not apply:
        print("DRY-RUN — APPLY=1 чтобы сторнировать некорректные зачисления TS5…")
        print("DONE")
        return

    if working < reverse_total:
        raise SystemExit(f"NOT ENOUGH: working={working} < reverse={reverse_total}")

    chain = Balance.objects.filter(type=3).first()
    tx_type = (
        TransactionType.objects.filter(name="Charge").first()
        or TransactionType.objects.filter(name="Deposit").first()
    )
    if chain is None or tx_type is None:
        raise SystemExit("Balance type=3 or Charge/Deposit type missing")

    reversed_sum = Decimal("0.00")
    with transaction.atomic():
        bal = Balance.objects.select_for_update().get(pk=trader.balance_usdt_id)
        if _money(bal.amount) < reverse_total:
            raise SystemExit(f"NOT ENOUGH under lock: working={bal.amount}")
        for row in bad:
            locked = CryptoDepositCredit.objects.select_for_update().get(pk=row.pk)
            if not locked.credited or locked.tx_id.lower() == KEEP_TX:
                continue
            if (locked.note or "").startswith("reversed"):
                continue
            amount = _money(locked.amount)
            Transaction.create(
                _from=bal,
                _to=chain,
                value=amount,
                _transaction_type=tx_type,
                _comment=f"Reverse incorrect cryptohub deposit {locked.tx_id[:16]}",
            )
            locked.credited = False
            locked.note = "reversed incorrect"
            locked.save(update_fields=["credited", "note"])
            reversed_sum += amount
            bal.refresh_from_db()
            print(f"  reversed {amount} tx={locked.tx_id}")

    trader.balance_usdt.refresh_from_db()
    credited_left = (
        CryptoDepositCredit.objects.filter(wallet=wallet, credited=True).aggregate(s=Sum("amount"))["s"]
        or 0
    )
    print(f"reversed_sum={reversed_sum}")
    print(f"working now={trader.balance_usdt.amount}")
    print(f"credited left on TS5={credited_left}")
    print("DONE")


if not str(__name__).startswith("basics."):
    run()
