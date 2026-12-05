"""Aggrepay local KZT: каскад + create C2C (карта) и PHONEKZT (телефон).

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_test_aggrepay_local_kzt.py

  AMOUNT=11000 DRY=1 ...   — только каскад, без create
  FORCE_PROCHUB=1 ...      — временно выключить astrum_local_kzt на PS (восстановит)
"""
from __future__ import annotations

import os
import uuid
from decimal import Decimal
from types import SimpleNamespace

from django.db import transaction
from rest_framework.exceptions import ValidationError

from basics.models import PaymentDetailsGroup, PaymentSystem
from merchant.models import Merchant, MerchantSolution
from payments.models import PayIn
from payments.payin_remap import local_kzt_cascade_for
from payments.prochub_client import prochub_trader_username
from payments.psp_payin import merchant_psp_priority_map, psp_routing_priority_for_trader
from payments.serializers import PayInPaymentCreateSerializer

MERCHANT = (os.environ.get("MERCHANT") or "aggrepay").strip()
AMOUNT = Decimal(os.environ.get("AMOUNT") or "11000")
DRY = (os.environ.get("DRY") or "0").strip().lower() in {"1", "true", "yes"}
FORCE_PROCHUB = (os.environ.get("FORCE_PROCHUB") or "0").strip().lower() in {"1", "true", "yes"}
PS_NAMES = [
    p.strip()
    for p in (os.environ.get("PS") or "C2C,PHONEKZT").split(",")
    if p.strip()
]


def _print_cascade(merchant: Merchant, ps: PaymentSystem) -> None:
    cmap = local_kzt_cascade_for(merchant, ps) or {}
    prio = merchant_psp_priority_map(merchant, ps) or {}
    print(f"\n=== cascade {ps.name} {getattr(ps.currency, 'symbol', None)} ===")
    print(f"  local_kzt_cascade={cmap}")
    print(f"  merchant_psp_priority_map={prio}")
    print(f"  prochub username={prochub_trader_username()!r} in_cascade={prochub_trader_username() in cmap}")
    groups = PaymentDetailsGroup.objects.filter(
        payment_system=ps,
        status=1,
        in_active=True,
    ).select_related("trader__user")
    for g in groups:
        uname = g.trader.user.username if g.trader and g.trader.user else "?"
        print(
            f"  group {g.id} trader={uname} in_active={g.in_active} status={g.status} "
            f"prio={psp_routing_priority_for_trader(g.trader, merchant=merchant, payment_system=ps)}"
        )
    sol = MerchantSolution.objects.filter(
        merchant=merchant, payment_system=ps, ftd=False, status=1
    ).first()
    print(
        f"  solution ftd=false status={getattr(sol, 'status', None)} "
        f"limits={getattr(sol, 'min_limit_in', None)}..{getattr(sol, 'max_limit_in', None)}"
    )


def _force_off_astrum(ps: PaymentSystem) -> list[str]:
    ids: list[str] = []
    qs = PaymentDetailsGroup.objects.filter(
        payment_system=ps,
        in_active=True,
        trader__user__username__iexact="astrum_local_kzt",
    )
    for g in qs:
        g.in_active = False
        g.save(update_fields=["in_active"])
        ids.append(str(g.id))
        print(f"  FORCE_PROCHUB off astrum_local_kzt {g.id}")
    return ids


def _restore(ids: list[str]) -> None:
    if not ids:
        return
    n = PaymentDetailsGroup.objects.filter(id__in=ids).update(in_active=True)
    print(f"  FORCE_PROCHUB restored {n} groups")


def _create(merchant: Merchant, ps_name: str) -> None:
    moid = f"aggre-local-{ps_name.lower()}-{uuid.uuid4().hex[:10]}g"
    payload = {
        "currency": "KZT",
        "ftd": False,
        "payment_system": ps_name,
        "amount": AMOUNT,
        "callback_url": "https://aggre-pro.com/callback/AVAPAY_TEST",
        "merchant_order_id": moid,
        "client": {"client_id": f"test-{uuid.uuid4().hex[:8]}"},
    }
    print(f"\n=== CREATE {ps_name} amount={AMOUNT} moid={moid} ===")
    request = SimpleNamespace(user=merchant.user)
    ser = PayInPaymentCreateSerializer(data=payload, context={"request": request})
    try:
        ser.is_valid(raise_exception=True)
        with transaction.atomic():
            pay_in = ser.save()
    except ValidationError as exc:
        print(f"  VALIDATION: {exc.detail}")
        return
    except Exception as exc:
        print(f"  FAIL: {type(exc).__name__}: {exc}")
        return

    pay_in.refresh_from_db()
    od = pay_in.order
    trader = "-"
    if od and od.payment_details and od.payment_details.group and od.payment_details.group.trader:
        trader = od.payment_details.group.trader.user.username
    print(
        f"  pay_in={pay_in.id} payin={getattr(pay_in.status, 'name', None)} "
        f"order={getattr(getattr(od, 'status', None), 'name', None)} trader={trader}"
    )
    print(f"  response: {ser.data}")
    from payments.models import PayInTraceLog, AstrumPayInSession, ProchubPayInSession, PayplatPayInSession

    for model, name in (
        (AstrumPayInSession, "astrum"),
        (ProchubPayInSession, "prochub"),
        (PayplatPayInSession, "payplat"),
    ):
        s = model.objects.filter(pay_in_id=pay_in.id).order_by("-id").first()
        if s is None:
            print(f"  [{name}] no session")
            continue
        print(f"  [{name}] create_response={s.create_response}")
    traces = PayInTraceLog.objects.filter(pay_in=pay_in).order_by("created_at")
    for t in traces:
        if t.direction in {"routing", "merchant_response"} or "out_" in (t.direction or ""):
            body = t.body if isinstance(t.body, dict) else {}
            note = t.note or ""
            if note in {
                "routing decision",
                "psp provider api",
                "psp fallback candidates",
                "psp provider fallback",
                "psp provider api failed",
                "declined",
            } or "out_" in (t.direction or ""):
                print(f"  trace {t.direction} {note} code={t.http_status_code} body={body}")


merchant = Merchant.objects.filter(user__username__iexact=MERCHANT).select_related("user").first()
if merchant is None:
    raise SystemExit(f"merchant {MERCHANT} not found")

print(f"merchant={merchant.user.username} amount={AMOUNT} dry={int(DRY)} force_prochub={int(FORCE_PROCHUB)}")
for name in PS_NAMES:
    ps = PaymentSystem.objects.filter(name=name, currency__symbol="KZT").select_related("currency").first()
    if ps is None:
        print(f"! no PS {name} KZT")
        continue
    _print_cascade(merchant, ps)

if DRY:
    print("DRY=1 skip create")
    raise SystemExit(0)

for name in PS_NAMES:
    ps = PaymentSystem.objects.filter(name=name, currency__symbol="KZT").first()
    disabled: list[str] = []
    try:
        if FORCE_PROCHUB and ps is not None:
            disabled = _force_off_astrum(ps)
        _create(merchant, name)
    finally:
        _restore(disabled)

print("DONE")
