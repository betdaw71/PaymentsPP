"""Списать страховой депозит команды под 0. Рабочий USDT не меняется.

Страховой лежит на TraderTeam.insurance_deposit. У resdfe и resdfe1
это пассив кассы. Списание ставит поле в 0 и не двигает balance_usdt.

Просмотр:
  docker compose exec -T app \\
    python manage.py shell < titanpay/basics/shell_zero_insurance_deposit.py

Списать:
  APPLY=1 docker compose exec -T -e APPLY app \\
    python manage.py shell < titanpay/basics/shell_zero_insurance_deposit.py

Другие логины: TRADERS=resdfe,resdfe1
"""
from __future__ import annotations

import os
from decimal import Decimal

from django.db import transaction

from basics.models import Trader, TraderTeam

APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes"}
RAW = (os.environ.get("TRADERS") or "resdfe,resdfe1").strip()
USERNAMES = [part.strip() for part in RAW.split(",") if part.strip()]


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(Decimal("0.01"))


def run() -> None:
    print(f"TRADERS={','.join(USERNAMES)} APPLY={APPLY}")
    teams: dict = {}
    for username in USERNAMES:
        trader = (
            Trader.objects.select_related("user", "team", "balance_usdt")
            .filter(user__username=username)
            .first()
        )
        if trader is None:
            print(f"  NOT FOUND trader {username}")
            continue
        if trader.team_id is None:
            print(f"  {username}: no team")
            continue
        team = trader.team
        working = _money(trader.balance_usdt.amount) if trader.balance_usdt_id else Decimal("0.00")
        print(
            f"  {username}: team={team.name} insurance={_money(team.insurance_deposit)} "
            f"working_usdt={working} (не меняется)"
        )
        teams.setdefault(team.id, team)

    if not teams:
        print("nothing to do")
        return
    if not APPLY:
        print("DRY-RUN — set APPLY=1 to set insurance_deposit=0")
        return

    with transaction.atomic():
        for team_id, team in teams.items():
            locked = TraderTeam.objects.select_for_update().get(pk=team_id)
            before = _money(locked.insurance_deposit)
            members = list(
                Trader.objects.filter(team=locked).values_list("user__username", flat=True)
            )
            if before <= 0:
                print(f"  skip team={locked.name} insurance={before} members={','.join(members)}")
                continue
            locked.insurance_deposit = Decimal("0.00")
            locked.save(update_fields=["insurance_deposit"])
            print(
                f"  ZERO team={locked.name} {before} -> 0.00 members={','.join(members)}"
            )


run()
