"""
Melbet KGS balance (balance_kgs / frozen_balance_kgs).

USDT (merchant.balance) и KZT (balance_kzt) не трогает.

Показать:
  docker compose exec -T -e MERCHANT_USERNAME=melbet \\
    app python manage.py shell < titanpay/basics/shell_melbet_kgs_balance.py

Обнулить KGS (available + frozen):
  docker compose exec -T -e APPLY=1 -e MERCHANT_USERNAME=melbet -e SET=0 \\
    app python manage.py shell < titanpay/basics/shell_melbet_kgs_balance.py

DELTA=+10000 / SET=12345 — только balance_kgs (не frozen), нужен APPLY=1.
"""
from __future__ import annotations

import os
from decimal import Decimal

from merchant.kzt_settlement import (
    MELBET_USERNAME,
    ensure_kgs_balances,
    get_melbet_merchant,
)

APPLY = os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}
uname = os.environ.get("MERCHANT_USERNAME", MELBET_USERNAME).strip() or MELBET_USERNAME
ZERO_FROZEN = os.environ.get("ZERO_FROZEN", "1").strip().lower() in {"1", "true", "yes", "on"}


def _show(m) -> None:
    m.refresh_from_db()
    print(f"[{m.user.username}] balance_kgs:        {m.balance_kgs.amount if m.balance_kgs_id else None}")
    print(f"[{m.user.username}] frozen_balance_kgs: {m.frozen_balance_kgs.amount if m.frozen_balance_kgs_id else None}")
    print(f"[{m.user.username}] balance_kzt:        {m.balance_kzt.amount if m.balance_kzt_id else None}  (untouched)")
    print(f"[{m.user.username}] balance USDT:       {m.balance.amount if m.balance_id else None}  (untouched)")


m = get_melbet_merchant(uname)
if m is None:
    print(f"merchant {uname} not found")
else:
    ensure_kgs_balances(m)
    m.refresh_from_db()
    print("=" * 60)
    print(f"melbet KGS balance APPLY={int(APPLY)}")
    _show(m)
    print("=" * 60)
    raw_set = os.environ.get("SET")
    raw_delta = os.environ.get("DELTA")
    if raw_set not in (None, "") or raw_delta not in (None, ""):
        if not APPLY:
            print("Dry run. Re-run with APPLY=1 to write.")
        else:
            if raw_set not in (None, ""):
                m.balance_kgs.amount = Decimal(str(raw_set))
                m.balance_kgs.save(update_fields=["amount"])
                print(f"[{uname}] SET balance_kgs={m.balance_kgs.amount}")
                if ZERO_FROZEN and Decimal(str(raw_set)) == 0:
                    m.frozen_balance_kgs.amount = Decimal("0")
                    m.frozen_balance_kgs.save(update_fields=["amount"])
                    print(f"[{uname}] SET frozen_balance_kgs=0")
            elif raw_delta not in (None, ""):
                m.balance_kgs.amount += Decimal(str(raw_delta))
                m.balance_kgs.save(update_fields=["amount"])
                print(f"[{uname}] DELTA -> balance_kgs={m.balance_kgs.amount}")
            _show(m)
