"""Опустить min pay-in до 10 для pandapay_kz_local (тест Astrum 10–100).

Меняет только нижнюю границу; max не трогаем.
Также min_amount_in у групп astrum_local / prochub на C2C+PHONEKZT.

  # осмотр
  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_lower_pandapay_local_min_limits.py

  # применить
  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_lower_pandapay_local_min_limits.py

Env:
  MERCHANT_USERNAMES=pandapay_kz_local
  MIN_IN=10
  PS_NAMES=C2C,C2CKZT,PHONEKZT
"""
from __future__ import annotations

import os
from decimal import Decimal

from django.conf import settings

from basics.models import PaymentDetailsGroup, PaymentSystem
from merchant.models import Merchant, MerchantSolution
from payments.astrum_client import astrum_local_trader_username
from payments.prochub_client import prochub_trader_username

APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}
MIN_IN = Decimal((os.environ.get("MIN_IN") or "10").strip() or "10")
MERCHANTS = [
    p.strip()
    for p in (os.environ.get("MERCHANT_USERNAMES") or "pandapay_kz_local").split(",")
    if p.strip()
]
PS_NAMES = [
    p.strip()
    for p in (
        os.environ.get("PS_NAMES")
        or f"{getattr(settings, 'C2C_NAME', None) or 'C2C'},"
        f"{getattr(settings, 'C2CKZT_NAME', None) or 'C2CKZT'},"
        f"{getattr(settings, 'PHONE_KZT_PS_NAME', None) or 'PHONEKZT'}"
    ).split(",")
    if p.strip()
]
TRADER_USERNAMES = {
    astrum_local_trader_username(),
    prochub_trader_username(),
}


def main() -> None:
    print(f"APPLY={APPLY} MIN_IN={MIN_IN} merchants={MERCHANTS} ps={PS_NAMES}")
    print(f"traders={sorted(TRADER_USERNAMES)}")

    ps_qs = list(PaymentSystem.objects.filter(name__in=PS_NAMES))
    found = {ps.name for ps in ps_qs}
    for name in PS_NAMES:
        if name not in found:
            print(f"! PaymentSystem {name!r} not found")

    for username in MERCHANTS:
        merchant = Merchant.objects.filter(user__username=username).select_related("user").first()
        if merchant is None:
            print(f"! merchant {username!r} not found")
            continue
        sols = (
            MerchantSolution.objects.filter(merchant=merchant, payment_system__in=ps_qs)
            .select_related("payment_system")
            .order_by("payment_system__name", "ftd")
        )
        print(f"\n=== merchant {username} solutions={sols.count()} ===")
        for sol in sols:
            before = f"{sol.min_limit_in}-{sol.max_limit_in}"
            changed = False
            if sol.min_limit_in != MIN_IN:
                if APPLY:
                    sol.min_limit_in = MIN_IN
                    sol.save(update_fields=["min_limit_in"])
                changed = True
            mark = " UPDATED" if (changed and APPLY) else (" would_update" if changed else "")
            print(
                f"  ps={sol.payment_system.name:10} ftd={sol.ftd} status={sol.status} "
                f"lim={before} -> min={MIN_IN} (max untouched){mark}"
            )

    groups = (
        PaymentDetailsGroup.objects.filter(
            payment_system__in=ps_qs,
            trader__user__username__in=TRADER_USERNAMES,
        )
        .select_related("trader__user", "payment_system")
        .order_by("payment_system__name", "trader__user__username")
    )
    print(f"\n=== cascade groups ({groups.count()}) ===")
    for g in groups:
        before = f"{g.min_amount_in}-{g.max_amount_in}"
        changed = g.min_amount_in != MIN_IN
        if changed and APPLY:
            g.min_amount_in = MIN_IN
            g.save(update_fields=["min_amount_in"])
        mark = " UPDATED" if (changed and APPLY) else (" would_update" if changed else "")
        print(
            f"  {g.trader.user.username}/{g.payment_system.name}: "
            f"status={g.status} in_active={g.in_active} lim={before} -> min={MIN_IN}{mark}"
        )

    if not APPLY:
        print("\nDRY-RUN — re-run with APPLY=1 to write")


main()
