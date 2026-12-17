"""
pipaym C2CKZT pay-in → только Asterisk (astrum_kzt), MDR 0%.

  docker compose exec -T app python manage.py shell \
    < titanpay/basics/shell_setup_pipaym_c2ckzt_astrum.py

  APPLY=1 — пишет solution, каскад мерчанта и включает группу astrum_kzt.

После деплоя кода (PIPAYM_C2CKZT_ASTERISK_ONLY=1 по умолчанию) rebuild не обязателен
для env: флаг уже в settings. Нужен migrate только если есть другие незакатанные.
"""
from __future__ import annotations

import os
import uuid
from decimal import Decimal

from django.contrib.auth.models import User

from basics.models import (
    Currency,
    PaymentDetails,
    PaymentDetailsGroup,
    PaymentSystem,
    Trader,
    TrafficType,
)
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant
from payments.astrum_client import astrum_trader_username
from payments.models import RoutingCascade, RoutingCascadeSlot

APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes"}
MERCHANT_USERNAME = (os.environ.get("PIPAYM_MERCHANT_USERNAME") or "pipaym").strip() or "pipaym"
PS_NAME = (os.environ.get("PS") or "C2CKZT").strip() or "C2CKZT"
MDR = Decimal(os.environ.get("PIPAYM_C2CKZT_MDR") or "0")
LIMITS = {
    "min_limit_in": Decimal(os.environ.get("PIPAYM_C2CKZT_MIN_IN") or "100"),
    "max_limit_in": Decimal(os.environ.get("PIPAYM_C2CKZT_MAX_IN") or "500000"),
    "min_limit_out": Decimal(os.environ.get("PIPAYM_C2CKZT_MIN_OUT") or "100"),
    "max_limit_out": Decimal(os.environ.get("PIPAYM_C2CKZT_MAX_OUT") or "500000"),
}
TRAFFIC_NAME = "Standard"


def _digits(n: int) -> str:
    raw = str(uuid.uuid4().int)
    return raw[:n].ljust(n, "0")


def ensure_astrum_group(trader: Trader, ps: PaymentSystem, kzt: Currency, traffic: TrafficType):
    group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps).first()
    if group is None:
        if not APPLY:
            print(f"  ! no {ps.name} group on {trader.user.username} — run with APPLY=1")
            return None
        group = PaymentDetailsGroup.objects.create(
            owner=f"Asterisk {ps.name}",
            trader=trader,
            payment_system=ps,
            currency=kzt,
            status=1,
            in_active=True,
            work_type="by_card",
            amount=Decimal("9999999"),
            min_amount_in=Decimal("100"),
            max_amount_in=Decimal("500000"),
        )
        print(f"  + group {group.id} {ps.name} {trader.user.username}")
    else:
        changed = []
        if group.status != 1:
            group.status = 1
            changed.append("status")
        if not group.in_active:
            group.in_active = True
            changed.append("in_active")
        if group.work_type != "by_card":
            group.work_type = "by_card"
            changed.append("work_type")
        if APPLY and changed:
            group.save(update_fields=changed)
            print(f"  ~ group {group.id} {changed}")
        else:
            print(f"  ~ group {group.id} status={group.status} in_active={group.in_active}")
    if traffic and not group.allowed_traffic.filter(pk=traffic.pk).exists():
        if APPLY:
            group.allowed_traffic.add(traffic)
            print(f"  + traffic {traffic.name} on group {group.id}")
        else:
            print(f"  ! traffic {traffic.name} missing on group {group.id} — APPLY=1")
    if not PaymentDetails.objects.filter(
        group=group, status=1, card_number__isnull=False, sberpay_enabled=False, sbp_enabled=False
    ).exists():
        if APPLY:
            card = _digits(16)
            PaymentDetails.objects.create(
                group=group,
                status=1,
                amount=Decimal("9999999"),
                card_number=card,
                deposit_number=_digits(20),
                sberpay_enabled=False,
                sbp_enabled=False,
            )
            print(f"  + stub card ****{card[-4:]}")
        else:
            print("  ! no stub card — APPLY=1")
    return group


def ensure_merchant_cascade(ps: PaymentSystem, merchant: Merchant, trader: Trader) -> None:
    cascade, created = RoutingCascade.objects.get_or_create(payment_system=ps, merchant=merchant)
    slots = list(cascade.slots.select_related("trader__user").order_by("position"))
    only_astrum = len(slots) == 1 and slots[0].trader_id == trader.id
    if only_astrum:
        print(f"  ~ cascade {ps.name}/{merchant.user.username}: {trader.user.username}")
        return
    if not APPLY:
        names = [
            (s.trader.user.username if s.trader_id and s.trader and s.trader.user else str(s.team_id))
            for s in slots
        ]
        print(f"  ! cascade now {names or 'empty'} — APPLY=1 to pin {trader.user.username}")
        return
    cascade.slots.all().delete()
    RoutingCascadeSlot.objects.create(cascade=cascade, trader=trader, position=1)
    print(f"  {'+' if created else '~'} cascade {ps.name}/{merchant.user.username} → {trader.user.username}")


def run() -> None:
    astrum_name = (os.environ.get("TRADER_USERNAME") or astrum_trader_username() or "astrum_kzt").strip()
    print("=" * 60)
    print(f"pipaym C2CKZT → {astrum_name}  MDR={MDR}%  APPLY={int(APPLY)}")
    print("=" * 60)

    merchant = Merchant.objects.select_related("user").filter(user__username__iexact=MERCHANT_USERNAME).first()
    if merchant is None:
        raise SystemExit(f"Merchant {MERCHANT_USERNAME} not found — сначала shell_create_pipaym_merchant.py")

    kzt = Currency.objects.filter(symbol="KZT").first()
    if kzt is None:
        raise SystemExit("Currency KZT not found")
    ps = PaymentSystem.objects.filter(name=PS_NAME, currency=kzt).first()
    if ps is None:
        ps = PaymentSystem.objects.filter(name__iexact=PS_NAME).first()
    if ps is None:
        raise SystemExit(f"PaymentSystem {PS_NAME} not found")

    traffic, _ = TrafficType.objects.get_or_create(name=TRAFFIC_NAME, defaults={"risk_level": 0})
    astrum_user = User.objects.filter(username__iexact=astrum_name).first()
    trader = Trader.objects.filter(user=astrum_user).first() if astrum_user else None
    if trader is None:
        raise SystemExit(f"Trader {astrum_name} not found — shell_create_astrum_trader.py / shell_ensure_astrum_payin_prod.py")
    if APPLY and trader.blocked:
        trader.blocked = False
        trader.save(update_fields=["blocked"])
        print(f"  ~ unblocked {astrum_name}")

    if APPLY:
        ensure_merchant_solution(
            merchant,
            ps,
            traffic,
            overwrite_limits=True,
            overwrite_mdr=True,
            limits=LIMITS,
            mdr_in=MDR,
            mdr_out=MDR,
        )
    else:
        from merchant.models import MerchantSolution

        sols = MerchantSolution.objects.filter(merchant=merchant, payment_system=ps)
        if not sols.exists():
            print("  ! no C2CKZT MerchantSolution — APPLY=1")
        for sol in sols:
            print(
                f"  ~ solution ftd={sol.ftd} status={sol.status} "
                f"mdr_in={sol.mdr_in}% in=[{sol.min_limit_in}..{sol.max_limit_in}]"
            )

    ensure_astrum_group(trader, ps, kzt, traffic)
    ensure_merchant_cascade(ps, merchant, trader)

    print("\nH2H: POST /api/v1/payments/in/h2h/")
    print(f"  currency=KZT  payment_system={ps.name}  ftd=false  amount=5567")
    print(f"  merchant={MERCHANT_USERNAME}  trader={astrum_name}  mdr={MDR}%")
    if not APPLY:
        print("\nDry-run. APPLY=1 to write.")


run()
