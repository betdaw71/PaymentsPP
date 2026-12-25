"""Включить ручной режим cryptohub и вернуть погашенные реки.

Без SMS auto_live через ~2 мин ставит группам status=5 (automatically disabled).
manual_mode=True: cron не гасит группы и поднимает уже погашенные status=5 → 1.

Просмотр:
  docker compose exec -T app \\
    python manage.py shell < titanpay/basics/shell_enable_cryptohub_manual_mode.py

Применить:
  APPLY=1 docker compose exec -T -e APPLY app \\
    python manage.py shell < titanpay/basics/shell_enable_cryptohub_manual_mode.py

Другой логин: TRADER=cryptohub
"""
from __future__ import annotations

import os

from django.db import transaction
from django.utils import timezone

from basics.models import PaymentDetailsGroup, Trader


def _apply() -> bool:
    return (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}


def _username() -> str:
    return (os.environ.get("TRADER") or "cryptohub").strip()


def run() -> None:
    username = _username()
    apply = _apply()
    print(f"TRADER={username} APPLY={int(apply)}")
    trader = (
        Trader.objects.select_related("user")
        .filter(user__username__iexact=username)
        .first()
    )
    if trader is None:
        raise SystemExit(f"NOT FOUND trader {username}")

    groups = list(
        PaymentDetailsGroup.objects.filter(trader=trader)
        .select_related("payment_system")
        .order_by("payment_system__name")
    )
    print(f"  manual_mode={trader.manual_mode} groups={len(groups)}")
    for group in groups:
        ps = group.payment_system.name if group.payment_system_id else "?"
        print(
            f"  group {ps} id={group.id} status={group.status} "
            f"in_active={group.in_active}"
        )

    if not apply:
        print("DRY-RUN — set APPLY=1 to set manual_mode=1 and revive status=5 groups")
        return

    with transaction.atomic():
        if not trader.manual_mode:
            trader.manual_mode = True
            trader.save(update_fields=["manual_mode"])
            print("  ~ manual_mode=True")
        else:
            print("  ~ manual_mode already on")

        revived = 0
        for group in PaymentDetailsGroup.objects.select_for_update().filter(trader=trader):
            fields = []
            if group.status == 5:
                group.status = 1
                fields.append("status")
                revived += 1
            group.auto_live = timezone.now()
            fields.append("auto_live")
            if not group.in_active:
                group.in_active = True
                fields.append("in_active")
            group.save(update_fields=fields)
            ps = group.payment_system.name if group.payment_system_id else "?"
            print(f"  ~ group {ps} status={group.status} in_active={group.in_active}")
        print(f"Done. revived_from_auto_off={revived}")


if not str(__name__).startswith("basics."):
    run()
