"""Pandapay local KZT tests: C2C HTTP 500 + PHONEKZT not active.

Разбор order id из письма + включение PHONEKZT на local-аккаунте.

  # осмотр
  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_fix_pandapay_local_kzt_tests.py

  # включить PHONEKZT для pandapay_kz_local (+ aggrepay если есть)
  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_fix_pandapay_local_kzt_tests.py

Env:
  ORDER_ID=29ec7ff3-1407-4718-804b-5e9dfc4e6a9c
  MERCHANT_USERNAMES=pandapay_kz_local,aggrepay
"""
from __future__ import annotations

import os
import traceback
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.db.models import Q
from django.utils import timezone

from basics.models import Currency, PaymentDetailsGroup, PaymentSystem, TraderTeamRates
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant, MerchantSolution
from payments.astrum_client import astrum_local_trader_username, profile_for_username
from payments.models import PayIn, PayInTraceLog
from payments.payin_remap import local_kzt_cascade_for, merchant_sends_c2c_kzt_as_transgran
from payments.prochub_client import prochub_trader_username

APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}
ORDER_ID = (
    os.environ.get("ORDER_ID") or "29ec7ff3-1407-4718-804b-5e9dfc4e6a9c"
).strip()
MERCHANTS = [
    p.strip()
    for p in (
        os.environ.get("MERCHANT_USERNAMES") or "pandapay_kz_local,aggrepay"
    ).split(",")
    if p.strip()
]
PHONE_PS = (getattr(settings, "PHONE_KZT_PS_NAME", None) or "PHONEKZT").strip() or "PHONEKZT"
CARD_PS = (getattr(settings, "C2C_NAME", None) or "C2C").strip() or "C2C"


def _print_solutions(merchant: Merchant, kzt: Currency) -> None:
    rows = (
        MerchantSolution.objects.filter(merchant=merchant, payment_system__currency=kzt)
        .select_related("payment_system", "traffic")
        .order_by("payment_system__name", "ftd")
    )
    print(f"  solutions KZT ({rows.count()}):")
    for row in rows:
        print(
            f"    ps={row.payment_system.name:10} ftd={row.ftd} status={row.status} "
            f"mdr_in={row.mdr_in} lim={row.min_limit_in}-{row.max_limit_in} "
            f"traffic={getattr(row.traffic, 'name', None)}"
        )


def _print_groups(ps: PaymentSystem) -> None:
    local_u = {astrum_local_trader_username(), prochub_trader_username()}
    groups = (
        PaymentDetailsGroup.objects.filter(payment_system=ps, trader__user__username__in=local_u)
        .select_related("trader__user")
        .order_by("trader__user__username")
    )
    print(f"  local groups on {ps.name}: {groups.count()}")
    for g in groups:
        print(
            f"    {g.trader.user.username}: status={g.status} in_active={g.in_active} "
            f"out_active={g.out_active} lim={g.min_amount_in}-{g.max_amount_in} id={g.id}"
        )


def _astrum_local_creds_ok() -> None:
    profile = profile_for_username(astrum_local_trader_username())
    print(f"  astrum_local trader={astrum_local_trader_username()}")
    print(f"    api_key_set={bool(getattr(profile, 'api_key', None) or getattr(settings, 'ASTRUM_LOCAL_API_KEY', ''))}")
    print(
        f"    private_key_set={bool(getattr(profile, 'private_key', None) or getattr(settings, 'ASTRUM_LOCAL_PRIVATE_KEY', ''))}"
    )
    print(
        f"    method_type_id={(getattr(settings, 'ASTRUM_LOCAL_METHOD_TYPE_ID', '') or '').strip()!r}"
    )
    print(
        f"    method_name_id={(getattr(settings, 'ASTRUM_LOCAL_METHOD_NAME_ID', '') or '').strip()!r}"
    )
    print(
        f"    phone_method_type_id={(getattr(settings, 'ASTRUM_LOCAL_PHONE_METHOD_TYPE_ID', '') or '').strip()!r}"
    )
    print(
        f"    phone_method_name_id={(getattr(settings, 'ASTRUM_LOCAL_PHONE_METHOD_NAME_ID', '') or '').strip()!r}"
    )


def inspect_order(order_id: str) -> None:
    print("-" * 72)
    print(f"ORDER {order_id}")
    pays = list(
        PayIn.objects.filter(Q(id=order_id) | Q(merchant_order_id=order_id))
        .select_related(
            "status",
            "merchant__user",
            "payment_system",
            "currency",
            "order__status",
            "order__payment_details__group__trader__user",
        )
        .order_by("-created_at")[:5]
    )
    if not pays:
        print("  PayIn not found — create likely crashed before PayIn save (true 500),")
        print("  or wrong merchant_order_id / account.")
        traces = list(
            PayInTraceLog.objects.filter(merchant_order_id=order_id).order_by("created_at")[:30]
        )
        print(f"  traces by merchant_order_id: {len(traces)}")
        for tr in traces:
            print(
                f"    {tr.created_at} {tr.direction} http={tr.status_code} "
                f"note={tr.note[:80]!r}"
            )
        return

    for pay in pays:
        trader = None
        order = pay.order
        if order and order.payment_details_id and order.payment_details and order.payment_details.group_id:
            trader = order.payment_details.group.trader
        uname = getattr(getattr(trader, "user", None), "username", None) or "—"
        print(f"  pay_in={pay.id}")
        print(f"  merchant={getattr(getattr(pay.merchant, 'user', None), 'username', None)}")
        print(f"  status={getattr(pay.status, 'name', None)} amount={pay.amount} {getattr(pay.currency, 'symbol', '')}")
        print(f"  ps={getattr(pay.payment_system, 'name', None)} created={pay.created_at}")
        print(f"  in_order={getattr(order, 'id', None)} status={getattr(getattr(order, 'status', None), 'name', None)}")
        print(f"  issuer={uname}")
        cascade = local_kzt_cascade_for(pay.merchant, pay.payment_system)
        print(f"  local_cascade={cascade}")
        print(f"  remaps_c2c_to_transgran={merchant_sends_c2c_kzt_as_transgran(pay.merchant)}")
        traces = list(PayInTraceLog.objects.filter(pay_in=pay).order_by("created_at")[:40])
        print(f"  traces={len(traces)}")
        for tr in traces:
            body = tr.body if isinstance(tr.body, dict) else {}
            elapsed = body.get("elapsed_ms")
            print(
                f"    {tr.created_at} {tr.direction} http={tr.status_code} "
                f"elapsed={elapsed} note={tr.note[:60]!r}"
            )


def ensure_prochub_c2c_group(kzt: Currency) -> None:
    """Prochub had rates on C2C but no group — local cascade second slot was missing."""
    import uuid
    from django.utils import timezone

    from basics.models import PaymentDetails, TrafficType, Trader

    card_ps = PaymentSystem.objects.filter(name=CARD_PS, currency=kzt).first()
    if card_ps is None:
        print(f"  ! {CARD_PS} missing, skip prochub group")
        return
    user = User.objects.filter(username=prochub_trader_username()).first()
    trader = Trader.objects.filter(user=user).first() if user else None
    if trader is None:
        print(f"  ! trader {prochub_trader_username()} missing")
        return
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    group = PaymentDetailsGroup.objects.filter(
        trader=trader, payment_system=card_ps, currency=kzt
    ).first()
    donor = PaymentDetailsGroup.objects.filter(
        trader=trader, payment_system__name=PHONE_PS, currency=kzt
    ).first()
    min_in = getattr(donor, "min_amount_in", Decimal("1000")) if donor else Decimal("1000")
    max_in = getattr(donor, "max_amount_in", Decimal("1000000")) if donor else Decimal("1000000")
    limit = getattr(donor, "limit_per_period", Decimal("50000000")) if donor else Decimal("50000000")
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            owner=f"{trader.user.username} {card_ps.name}",
            trader=trader,
            currency=kzt,
            payment_system=card_ps,
            status=1,
            amount=Decimal("9999999"),
            in_active=True,
            out_active=False,
            min_amount_in=min_in,
            max_amount_in=max_in,
            work_type="by_card",
            deposit_number_on=False,
            auto_live=timezone.now(),
            limit_per_period=limit,
        )
        group.allowed_traffic.add(traffic)
        print(f"  + prochub C2C group {group.id}")
    else:
        changed = []
        for field, value in (
            ("status", 1),
            ("in_active", True),
            ("out_active", False),
            ("min_amount_in", min_in),
            ("max_amount_in", max_in),
            ("limit_per_period", limit),
        ):
            if getattr(group, field) != value:
                setattr(group, field, value)
                changed.append(field)
        if changed:
            group.save(update_fields=changed)
        if not group.allowed_traffic.filter(pk=traffic.pk).exists():
            group.allowed_traffic.add(traffic)
        print(f"  ~ prochub C2C group {group.id} in_active={group.in_active}")
    if not PaymentDetails.objects.filter(group=group, status=1).exists():
        PaymentDetails.objects.create(
            group=group,
            status=1,
            amount=Decimal("9999999"),
            card_number=f"4{str(uuid.uuid4().int % 10**15).zfill(15)}",
            deposit_number=str(uuid.uuid4().int % 10**20).zfill(20),
            sberpay_enabled=False,
            sbp_enabled=False,
        )
        print("    + stub card for prochub C2C")


def enable_phonekzt(kzt: Currency) -> None:
    phone_ps = PaymentSystem.objects.filter(name=PHONE_PS, currency=kzt).first()
    card_ps = PaymentSystem.objects.filter(name=CARD_PS, currency=kzt).first()
    if phone_ps is None:
        print(f"! PaymentSystem {PHONE_PS} KZT missing — run shell_setup_local_phonekzt.py APPLY=1 first")
        return
    if not phone_ps.in_on:
        phone_ps.in_on = True
        phone_ps.save(update_fields=["in_on"])
        print(f"  ~ enabled in_on on {PHONE_PS}")

    from basics.models import TrafficType

    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    for uname in MERCHANTS:
        user = User.objects.filter(username=uname).first()
        merchant = Merchant.objects.filter(user=user).first() if user else None
        if merchant is None:
            print(f"  ! merchant {uname} not found")
            continue
        limits = {
            "min_limit_in": Decimal("1000"),
            "max_limit_in": Decimal("1000000"),
            "min_limit_out": Decimal("1000"),
            "max_limit_out": Decimal("1000000"),
        }
        if card_ps is not None:
            donor = MerchantSolution.objects.filter(
                merchant=merchant, payment_system=card_ps, ftd=False
            ).first() or MerchantSolution.objects.filter(
                merchant=merchant, payment_system=card_ps
            ).first()
            if donor is not None:
                limits = {
                    "min_limit_in": donor.min_limit_in,
                    "max_limit_in": donor.max_limit_in,
                    "min_limit_out": donor.min_limit_out,
                    "max_limit_out": donor.max_limit_out,
                }
        ensure_merchant_solution(
            merchant,
            phone_ps,
            traffic,
            overwrite_limits=False,
            limits=limits,
            mdr_in=Decimal("8.5"),
        )
        # force active if ensure left status off
        updated = MerchantSolution.objects.filter(
            merchant=merchant, payment_system=phone_ps
        ).exclude(status=1).update(status=1)
        print(f"  ~ {uname} PHONEKZT solutions active (reactivated={updated})")
        _print_solutions(merchant, kzt)


def run() -> None:
    print("=" * 72)
    print(f"Pandapay local KZT tests  APPLY={int(APPLY)}  order={ORDER_ID}")
    print("=" * 72)
    kzt = Currency.objects.filter(symbol="KZT").first()
    if kzt is None:
        raise SystemExit("no KZT")

    print("\n== merchants ==")
    for uname in MERCHANTS + ["pandapay", "pandapay_local_kzt"]:
        user = User.objects.filter(username=uname).first()
        merchant = Merchant.objects.filter(user=user).first() if user else None
        if merchant is None:
            print(f"  {uname}: MISSING")
            continue
        print(f"  {uname}: ok id={merchant.id} remap_transgran={merchant_sends_c2c_kzt_as_transgran(merchant)}")
        _print_solutions(merchant, kzt)

    print("\n== payment systems ==")
    for name in (CARD_PS, PHONE_PS, "C2CKZT"):
        ps = PaymentSystem.objects.filter(name=name, currency=kzt).first()
        if ps is None:
            print(f"  {name}: MISSING")
            continue
        print(f"  {name}: id={ps.id} in_on={ps.in_on} rate={ps.usdt_exchange_rate}")
        _print_groups(ps)
        rates = TraderTeamRates.objects.filter(
            payment_system=ps,
            team__trader__user__username__in=[
                astrum_local_trader_username(),
                prochub_trader_username(),
            ],
        ).select_related("team")
        for r in rates:
            print(f"    rate team={r.team.name} mdr_in={r.mdr_in}")

    print("\n== astrum local creds ==")
    try:
        _astrum_local_creds_ok()
    except Exception:
        traceback.print_exc()

    inspect_order(ORDER_ID)

    # recent failed creates for local merchants
    print("\n== recent PayIns (local merchants, 6h) ==")
    since = timezone.now() - timedelta(hours=6)
    recent = (
        PayIn.objects.filter(
            merchant__user__username__in=MERCHANTS + ["pandapay_kz_local", "pandapay"],
            created_at__gte=since,
            currency=kzt,
        )
        .select_related("status", "payment_system", "merchant__user")
        .order_by("-created_at")[:30]
    )
    for row in recent:
        print(
            f"  {row.created_at} {row.merchant.user.username} {row.payment_system.name} "
            f"{row.amount} {getattr(row.status, 'name', None)} moid={row.merchant_order_id}"
        )

    if APPLY:
        print("\n== APPLY: prochub C2C group + PHONEKZT ==")
        ensure_prochub_c2c_group(kzt)
        enable_phonekzt(kzt)
    else:
        print(
            "\nDry-run only. APPLY=1 enables PHONEKZT + ensures prochub C2C group."
        )
    print("DONE")


run()
