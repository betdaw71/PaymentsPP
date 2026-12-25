"""
Живой H2H pipaym → C2CKZT (тот же body, что у мерчанта).

  docker compose exec -T app python manage.py shell \
    < titanpay/basics/shell_test_pipaym_c2ckzt.py

  APPLY=1 — создаёт заявку 5567 KZT и печатает реквизиты Asterisk.
  KEEP=1  — не отменяет после теста (по умолчанию cancel, чтобы не висела сделка).

Dry-run без APPLY только проверяет каскад, баланс astrum_kzt и ключи API.
"""
from __future__ import annotations

import json
import os
import uuid
from decimal import Decimal
from types import SimpleNamespace

from django.conf import settings
from django.db import transaction
from rest_framework.exceptions import ValidationError

from basics.models import PaymentDetailsGroup, PaymentSystem, Trader
from merchant.models import Merchant
from payments.astrum_client import astrum_trader_username
from payments.models import AstrumPayInSession, PayIn, PayInTraceLog
from payments.psp_payin import (
    merchant_psp_priority_map,
    pipaym_c2ckzt_asterisk_only,
    trader_covers_inflow,
)
from payments.serializers import PayInPaymentCreateSerializer

APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes"}
KEEP = (os.environ.get("KEEP") or "").strip().lower() in {"1", "true", "yes"}
MERCHANT = (os.environ.get("MERCHANT") or "pipaym").strip() or "pipaym"
PS_NAME = (os.environ.get("PS") or "C2CKZT").strip() or "C2CKZT"
AMOUNT = Decimal(os.environ.get("AMOUNT") or "5567")


def _dump(obj, limit=1200) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, default=str)
    except TypeError:
        text = str(obj)
    return text[:limit]


def preflight(merchant: Merchant, ps: PaymentSystem, trader: Trader) -> Decimal:
    print("=" * 60)
    print(f"pipaym H2H test merchant={merchant.user.username} ps={ps.name} amount={AMOUNT}")
    print(f"  asterisk_only={pipaym_c2ckzt_asterisk_only(merchant, ps)}")
    print(f"  cascade={merchant_psp_priority_map(merchant, ps)}")
    bal = Decimal(str(getattr(getattr(trader, "balance_usdt", None), "amount", 0) or 0))
    credit = Decimal(str(getattr(trader, "credit_limit", 0) or 0))
    rate = ps.get_rate() or Decimal("1")
    need = (AMOUNT / rate) if rate else Decimal("0")
    print(f"  trader={trader.user.username} blocked={trader.blocked} usdt={bal} credit={credit} need≈{need}")
    print(f"  covers_inflow={trader_covers_inflow(trader, need)}")
    api = bool((getattr(settings, "ASTRUM_API_KEY", None) or "").strip())
    pk = bool((getattr(settings, "ASTRUM_PRIVATE_KEY", None) or "").strip())
    mt = getattr(settings, "ASTRUM_METHOD_TYPE_ID", None)
    print(f"  ASTRUM_API_KEY={int(api)} PRIVATE_KEY={int(pk)} METHOD_TYPE_ID={mt or '-'}")
    groups = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps).select_related("trader__user")
    for g in groups:
        print(
            f"  group {g.id} status={g.status} in_active={g.in_active} "
            f"vol={g.current_volume}/{g.limit_per_period}"
        )
    if not api or not pk:
        print("  ! Asterisk API keys empty — create упадёт на запросе в astrum.ac")
    return need


def create_payin(merchant: Merchant) -> PayIn | None:
    moid = f"pcf06a55f-test-{uuid.uuid4().hex[:10]}i"
    payload = {
        "currency": "KZT",
        "ftd": False,
        "payment_system": PS_NAME,
        "amount": AMOUNT,
        "callback_url": "https://pipay.su/callback/AVAPAY_C2C_KZ",
        "merchant_order_id": moid,
        "client": {"client_id": "test-user_pipay"},
    }
    print(f"\n=== CREATE {payload} ===")
    ser = PayInPaymentCreateSerializer(
        data=payload,
        context={"request": SimpleNamespace(user=merchant.user)},
    )
    try:
        ser.is_valid(raise_exception=True)
        with transaction.atomic():
            pay_in = ser.save()
    except ValidationError as exc:
        print(f"FAIL validation: {exc.detail}")
        return None
    except Exception as exc:
        print(f"FAIL {type(exc).__name__}: {exc}")
        return None

    pay_in.refresh_from_db()
    order = pay_in.order
    trader_name = "-"
    if order and order.payment_details_id and order.payment_details.group and order.payment_details.group.trader:
        trader_name = order.payment_details.group.trader.user.username
    details = (ser.data or {}).get("payment_details") or {}
    print(
        f"  pay_in={pay_in.id} status={getattr(pay_in.status, 'name', None)} "
        f"order={getattr(getattr(order, 'status', None), 'name', None)} trader={trader_name}"
    )
    print(f"  payment_details={_dump(details)}")
    session = AstrumPayInSession.objects.filter(pay_in=pay_in).first()
    if session is None:
        print("  [astrum] no session")
    else:
        print(f"  [astrum] deal={session.provider_deal_id} resp={_dump(session.create_response)}")
    for t in PayInTraceLog.objects.filter(pay_in=pay_in).order_by("created_at"):
        if t.note in {
            "routing decision",
            "psp provider api",
            "psp provider api failed",
            "declined",
        } or t.direction in {"merchant_response", "out_create"}:
            print(f"  trace {t.direction} {t.note} { _dump(t.body, 400)}")

    ok = (
        getattr(pay_in.status, "name", None) not in {"Declined", "Failed"}
        and trader_name == astrum_trader_username()
        and bool(details.get("card_number") or details.get("phone") or details.get("payment_form_url"))
    )
    print("PASS" if ok else "FAIL — нет реквизитов Asterisk")
    return pay_in


def cancel_payin(pay_in: PayIn) -> None:
    from payments.psp_payin import cancel_psp_if_linked
    from trade.models import InOrder

    if pay_in is None or pay_in.order_id is None:
        return
    if getattr(pay_in.status, "name", None) in {"Declined", "Failed", "Success"}:
        return
    try:
        with transaction.atomic():
            order = InOrder.objects.select_for_update().get(id=pay_in.order_id)
            order.cancel_order()
        cancel_psp_if_linked(pay_in)
        pay_in.refresh_from_db()
        print(f"  cancelled pay_in={pay_in.id} status={getattr(pay_in.status, 'name', None)}")
    except Exception as exc:
        print(f"  ! cancel failed: {exc}")


merchant = Merchant.objects.select_related("user").filter(user__username__iexact=MERCHANT).first()
if merchant is None:
    raise SystemExit(f"merchant {MERCHANT} not found")
ps = PaymentSystem.objects.filter(name=PS_NAME, currency__symbol="KZT").select_related("currency").first()
if ps is None:
    ps = PaymentSystem.objects.filter(name__iexact=PS_NAME).select_related("currency").first()
if ps is None:
    raise SystemExit(f"PS {PS_NAME} not found")
astrum_name = astrum_trader_username()
trader = (
    Trader.objects.select_related("user", "balance_usdt")
    .filter(user__username__iexact=astrum_name)
    .first()
)
if trader is None:
    raise SystemExit(f"trader {astrum_name} not found")

preflight(merchant, ps, trader)
if not APPLY:
    print("\nDry-run. APPLY=1 to create the same H2H as pipaym.")
    raise SystemExit(0)

pay_in = create_payin(merchant)
if pay_in is not None and not KEEP:
    cancel_payin(pay_in)
print("DONE")
