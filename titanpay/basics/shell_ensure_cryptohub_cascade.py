"""Показать cryptohub в каскадах KZT: ставки + setup-группа без реквизитов.

Пул каскада раньше брал только PaymentDetailsGroup. У cryptohub после clone
были TraderTeamRates, но групп не было — команда не отображалась.

Просмотр:
  docker compose exec -T app \\
    python manage.py shell < titanpay/basics/shell_ensure_cryptohub_cascade.py

Применить:
  APPLY=1 docker compose exec -T -e APPLY app \\
    python manage.py shell < titanpay/basics/shell_ensure_cryptohub_cascade.py

Другой логин / методы: TRADER=cryptohub PS=C2CKZT,C2C
"""
from __future__ import annotations

import os
from decimal import Decimal

from django.db import transaction

from basics.models import PaymentDetailsGroup, PaymentSystem, Trader, TraderTeamRates

APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}
USERNAME = (os.environ.get("TRADER") or "cryptohub").strip()
RAW_PS = (os.environ.get("PS") or "C2CKZT").strip()
PS_NAMES = [part.strip() for part in RAW_PS.split(",") if part.strip()]
MDR = Decimal((os.environ.get("MDR") or "2").strip() or "2")
XE = Decimal((os.environ.get("XE") or "1.01").strip() or "1.01")


def run() -> None:
    print(f"TRADER={USERNAME} PS={','.join(PS_NAMES)} APPLY={int(APPLY)}")
    trader = (
        Trader.objects.select_related("user", "team", "currency")
        .filter(user__username__iexact=USERNAME)
        .first()
    )
    if trader is None:
        raise SystemExit(f"NOT FOUND trader {USERNAME}")
    if trader.team_id is None:
        raise SystemExit(f"{USERNAME}: no team")

    systems = list(
        PaymentSystem.objects.filter(name__in=PS_NAMES).select_related("currency").order_by("name")
    )
    found = {ps.name for ps in systems}
    missing = [name for name in PS_NAMES if name not in found]
    if missing:
        raise SystemExit(f"payment systems not found: {', '.join(missing)}")

    for ps in systems:
        rate = TraderTeamRates.objects.filter(team=trader.team, payment_system=ps).first()
        group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps).first()
        cur = ps.currency.symbol if ps.currency_id else "?"
        rate_s = (
            f"mdr={rate.mdr_in} xe={rate.xe_markup}"
            if rate is not None
            else "NO RATE"
        )
        group_s = (
            f"group={group.id} status={group.status} in_active={group.in_active}"
            if group is not None
            else "NO GROUP"
        )
        print(f"  {ps.name} {cur}: {rate_s}; {group_s}")

    if not APPLY:
        print("DRY-RUN — set APPLY=1 to ensure rates + setup groups")
        return

    with transaction.atomic():
        for ps in systems:
            rate, made = TraderTeamRates.objects.get_or_create(
                team=trader.team,
                payment_system=ps,
                defaults={"mdr_in": MDR, "mdr_out": MDR, "xe_markup": XE},
            )
            if not made:
                changed = []
                if rate.mdr_in != MDR:
                    rate.mdr_in = MDR
                    changed.append("mdr_in")
                if rate.mdr_out != MDR:
                    rate.mdr_out = MDR
                    changed.append("mdr_out")
                if rate.xe_markup != XE:
                    rate.xe_markup = XE
                    changed.append("xe_markup")
                if changed:
                    rate.save(update_fields=changed)
                    print(f"  ~ rate {ps.name} {','.join(changed)}")
                else:
                    print(f"  ~ rate {ps.name}")
            else:
                print(f"  + rate {ps.name} mdr={MDR} xe={XE}")

            group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps).first()
            if group is None:
                group = PaymentDetailsGroup.objects.create(
                    trader=trader,
                    payment_system=ps,
                    currency=ps.currency or trader.currency,
                    status=7,
                    in_active=True,
                    out_active=True,
                    owner=USERNAME,
                    work_type="by_card",
                )
                print(f"  + group {ps.name} setup id={group.id}")
            else:
                print(f"  ~ group {ps.name} id={group.id} status={group.status}")

    print("Done. Open Cascades → KZT → C2CKZT — cryptohub should be in the pool.")


if not str(__name__).startswith("basics."):
    run()
