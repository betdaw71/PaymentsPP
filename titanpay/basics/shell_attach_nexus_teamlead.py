"""Привязать команды Nexus к тимлиду: 0.2% от оборота заявки (usd_amount).

Доля пишется в TraderTeam.teamlead / teamlead_percentage.
На закрытии in и out тимлид получает usd_amount × 0.2 / 100 с баланса трейдера.

По умолчанию оба кабинета: nexus1 и nexus_local_kzt.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_attach_nexus_teamlead.py

  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_attach_nexus_teamlead.py

  TEAMLEAD=cardsmg PCT=0.2 TRADERS=nexus1,nexus_local_kzt
"""
from __future__ import annotations

import os
from decimal import Decimal

from django.contrib.auth.models import User

from basics.models import TeamLead, Trader, TraderTeam
from payments.nexus_client import nexus_local_trader_username, nexus_trader_username

APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes"}
TEAMLEAD = (os.environ.get("TEAMLEAD") or "cardsmg").strip()
PCT = Decimal((os.environ.get("PCT") or "0.2").strip())


def _trader_usernames() -> list[str]:
    raw = (os.environ.get("TRADERS") or "").strip()
    if raw:
        names = [part.strip() for part in raw.split(",") if part.strip()]
    else:
        names = [nexus_trader_username(), nexus_local_trader_username()]
    out: list[str] = []
    for name in names:
        if name not in out:
            out.append(name)
    return out


def run() -> None:
    print(
        f"=== nexus → teamlead {TEAMLEAD} pct={PCT}% of turnover APPLY={int(APPLY)} ===",
        flush=True,
    )
    lead = (
        TeamLead.objects.select_related("user", "balance")
        .filter(user__username__iexact=TEAMLEAD)
        .first()
    )
    if lead is None:
        user = User.objects.filter(username__iexact=TEAMLEAD).first()
        print(f"FAIL: teamlead {TEAMLEAD!r} not found. user_exists={int(user is not None)}")
        near = list(
            TeamLead.objects.select_related("user")
            .filter(user__username__icontains=TEAMLEAD[:4])
            .values_list("user__username", flat=True)[:10]
        )
        if near:
            print(f"  similar teamleads: {near}")
        return

    balance = lead.balance.amount if lead.balance_id else None
    print(f"teamlead id={lead.id} username={lead.user.username} balance={balance}")

    for username in _trader_usernames():
        trader = (
            Trader.objects.select_related("user", "team", "team__teamlead", "team__teamlead__user")
            .filter(user__username=username)
            .first()
        )
        if trader is None:
            print(f"  ! trader {username} not found")
            continue
        team = trader.team
        if team is None:
            print(f"  ! trader {username} has no team")
            continue
        others = list(
            Trader.objects.filter(team=team)
            .exclude(pk=trader.pk)
            .values_list("user__username", flat=True)
        )
        current = None
        if team.teamlead_id and team.teamlead and team.teamlead.user_id:
            current = team.teamlead.user.username
        print(
            f"  {username} team={team.name!r} teamlead={current} "
            f"pct={team.teamlead_percentage}% others={others or '-'}"
        )
        same_lead = team.teamlead_id == lead.id
        same_pct = Decimal(str(team.teamlead_percentage or 0)) == PCT
        if same_lead and same_pct:
            print("    already set")
            continue
        print(f"    → teamlead={lead.user.username} pct={PCT}%")
        if not APPLY:
            continue
        team.teamlead = lead
        team.teamlead_percentage = PCT
        team.save(update_fields=["teamlead", "teamlead_percentage"])
        fresh = TraderTeam.objects.select_related("teamlead__user").get(pk=team.pk)
        print(
            f"    saved teamlead={fresh.teamlead.user.username} "
            f"pct={fresh.teamlead_percentage}%"
        )

    if not APPLY:
        print("dry-run. APPLY=1 запишет привязку.")
    print("DONE")


run()
