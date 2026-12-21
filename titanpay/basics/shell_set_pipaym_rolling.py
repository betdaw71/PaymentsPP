"""Поставить мерчанту pipaym rolling reserve 1000 USDT.

Без APPLY=1 только печатает текущее значение.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_set_pipaym_rolling.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_set_pipaym_rolling.py
"""
from __future__ import annotations

import os
from decimal import Decimal

from merchant.models import Merchant

TARGET = Decimal("1000.00")


def run() -> None:
    username = (os.environ.get("PIPAYM_USERNAME") or "pipaym").strip() or "pipaym"
    apply = os.environ.get("APPLY", "").strip() == "1"
    merchant = Merchant.objects.select_related("user").filter(user__username=username).first()
    if merchant is None:
        raise SystemExit(f"merchant {username} not found")
    current = Decimal(str(merchant.rolling_reserve or 0)).quantize(Decimal("0.01"))
    print(f"{username} rolling_reserve={current} -> {TARGET}")
    if not apply:
        print("dry-run, nothing written")
        return
    merchant.rolling_reserve = TARGET
    merchant.save(update_fields=["rolling_reserve"])
    merchant.refresh_from_db(fields=["rolling_reserve"])
    print(f"written {username} rolling_reserve={merchant.rolling_reserve}")


# manage.py shell выполняет файл с __name__ = django.core.management.commands.shell.
# Импорт из теста идёт как basics.shell_set_pipaym_rolling и сам ничего не пишет.
if not str(__name__).startswith("basics."):
    run()
