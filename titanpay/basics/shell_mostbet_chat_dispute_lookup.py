"""Сверка заявок из чата саппорта Mostbet (VIP / Expired vs Success).

Только чтение. Быстрый lookup только по UUID/moid — без скана trace body.

  cd ~/project && docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_mostbet_chat_dispute_lookup.py
"""
from __future__ import annotations

import importlib
import sys
from uuid import UUID

from payments.models import PayIn
from payments.psp_payin import _PSP_SESSION_PROVIDER_FIELDS, psp_external_reference
from trade.models import InOrder, InOrderStatusChange

MOIDS = [
    "bb4b3244-0f6e-4df8-9517-daee18d7e313",
    "28b331cb-25ba-4bd3-9448-d55602c90e09",
    "a670d551-ff4f-44e4-88f0-a72648c4f901",
    "330a1ca7-7457-4f86-9a85-cdeda2da7898",
    "df7936b1-975e-4d8f-a17a-5d3a68160d4f",
    "32aee268-2450-4fb0-a2fd-ee62b4ecb1ef",
    "9020b2c9-8486-4002-87de-877a7250abad",
]

# Числовые ID из чата — ищем только точным совпадением PSP external id (без icontains по trace)
EXTRA_EXACT = [
    "1184246158",
    "260874138",
    "9397815",
    "1175248231",
    "260699566",
    "8072158",
    "1169530557",
]

REJECTION_MAP = {
    "no-pay": "No payment",
    "inc-check": "Incorrect check",
    "wr-req": "Wrong reqs",
    "wr-dir": "Wrong SBP direction",
}


def _p(msg: str = "") -> None:
    print(msg, flush=True)


def cands(raw: str) -> list[str]:
    out = [raw]
    if not raw.endswith("g"):
        out.append(raw + "g")
    else:
        out.append(raw[:-1])
    return list(dict.fromkeys(out))


def find_pay_in(raw: str):
    for token in cands(raw):
        pi = (
            PayIn.objects.filter(merchant_order_id=token)
            .select_related(
                "status",
                "currency",
                "payment_system",
                "merchant__user",
                "order__status",
                "order__payment_details__group__trader__user",
            )
            .first()
        )
        if pi:
            return pi, "moid", token
        try:
            uid = UUID(token)
        except Exception:
            continue
        pi = (
            PayIn.objects.filter(id=uid)
            .select_related(
                "status",
                "currency",
                "payment_system",
                "merchant__user",
                "order__status",
                "order__payment_details__group__trader__user",
            )
            .first()
        )
        if pi:
            return pi, "pay_in.id", token
        order = InOrder.objects.filter(id=uid).only("id").first()
        if order:
            pi = (
                PayIn.objects.filter(order_id=order.id)
                .select_related(
                    "status",
                    "currency",
                    "payment_system",
                    "merchant__user",
                    "order__status",
                    "order__payment_details__group__trader__user",
                )
                .order_by("-created_at")
                .first()
            )
            if pi:
                return pi, "in_order.id", token
    return None, None, None


def dump_sessions(pi: PayIn) -> None:
    for model_path, provider, field_name in _PSP_SESSION_PROVIDER_FIELDS:
        mod, cls = model_path.rsplit(".", 1)
        model = getattr(importlib.import_module(mod), cls)
        try:
            s = model.objects.filter(pay_in_id=pi.id).order_by("-id").first()
        except Exception as exc:
            _p(f"  PSP {provider} lookup err={exc}")
            continue
        if s is None:
            continue
        wh = getattr(s, "last_webhook_payload", None) or {}
        interesting = {}
        if isinstance(wh, dict):
            for k in (
                "status",
                "sub_status",
                "state",
                "outcome",
                "reason",
                "cancel_reason",
                "message",
                "error",
                "amount",
                "paid_amount",
                "fact_amount",
            ):
                if k in wh:
                    interesting[k] = wh.get(k)
        _p(
            f"  PSP {provider} ext={getattr(s, field_name, None)} "
            f"last_status={getattr(s, 'last_notified_status', '')!r} interesting={interesting}"
        )


def dump_one(raw: str) -> None:
    _p("\n" + "=" * 72)
    _p(f"QUERY {raw}")
    pi, how, token = find_pay_in(raw)
    if not pi:
        _p("  NOT FOUND")
        return
    order = pi.order
    trader = "-"
    if order and order.payment_details and order.payment_details.group and order.payment_details.group.trader:
        trader = getattr(order.payment_details.group.trader.user, "username", None) or "-"
    _p(f"  via={how} token={token}")
    _p(f"  pay_in={pi.id} moid={pi.merchant_order_id}")
    _p(
        f"  merchant={getattr(getattr(pi.merchant, 'user', None), 'username', None)} "
        f"{getattr(pi.currency, 'symbol', None)} {getattr(pi.payment_system, 'name', None)} "
        f"amount={pi.amount}"
    )
    _p(
        f"  pay_in.status={getattr(pi.status, 'name', None)} "
        f"created={pi.created_at} updated={pi.updated_at}"
    )
    if not order:
        _p("  order=NONE")
    else:
        _p(
            f"  in_order={order.id} status={getattr(order.status, 'name', None)} "
            f"recalculated={getattr(order, 'recalculated', None)} "
            f"amount={order.amount} rej={order.rejection_reason!r} "
            f"({REJECTION_MAP.get(order.rejection_reason, '-')})"
        )
        _p(f"  trader={trader} created={order.creation_date} completed={order.completion_date}")
        for ch in (
            InOrderStatusChange.objects.filter(order=order)
            .select_related("status")
            .order_by("created_at")
        ):
            _p(f"    {ch.created_at} -> {ch.status.name} (+{ch.timedelta}s)")
    ref = psp_external_reference(pi)
    if ref:
        _p(f"  psp_ref={ref}")
    dump_sessions(pi)
    ps = getattr(pi.status, "name", None)
    os_ = getattr(getattr(order, "status", None), "name", None) if order else None
    if ps == "Success" and os_ and os_ != "Completed":
        _p(f"  !! MISMATCH pay_in=Success but in_order={os_}")
    if os_ == "Completed" and ps and ps != "Success":
        _p(f"  !! MISMATCH in_order=Completed but pay_in={ps}")
    if ps == "Failed" and os_ == "Expired":
        _p("  note: Failed+Expired = типичный TTL/auto_decline путь")
    if ps == "Success" and os_ == "Completed":
        _p("  note: у нас SUCCESS/Completed")


_p("=== Mostbet chat disputes (unique MOIDs) ===")
_p(f"unique_moids={len(MOIDS)}")
sys.stdout.flush()

for raw in MOIDS:
    dump_one(raw)

_p("\n=== Extra numeric tokens (exact PSP id only) ===")
for raw in EXTRA_EXACT:
    found = False
    for model_path, provider, field_name in _PSP_SESSION_PROVIDER_FIELDS:
        mod, cls = model_path.rsplit(".", 1)
        model = getattr(importlib.import_module(mod), cls)
        for f in (field_name, "external_id"):
            if not hasattr(model, f):
                continue
            # exact match only — no icontains
            try:
                s = model.objects.filter(**{f: raw}).order_by("-id").first()
            except Exception:
                continue
            if s is None:
                # some fields are int
                try:
                    s = model.objects.filter(**{f: int(raw)}).order_by("-id").first()
                except Exception:
                    s = None
            if s is None:
                continue
            pi = (
                PayIn.objects.filter(id=s.pay_in_id)
                .select_related("status", "order__status")
                .first()
            )
            _p(
                f"  {raw} -> PSP {provider}.{f}={getattr(s, f, None)} "
                f"pay_in={s.pay_in_id} "
                f"payin={getattr(getattr(pi, 'status', None), 'name', None)} "
                f"order={getattr(getattr(getattr(pi, 'order', None), 'status', None), 'name', None)} "
                f"moid={getattr(pi, 'merchant_order_id', None)} "
                f"amount={getattr(pi, 'amount', None)}"
            )
            found = True
            break
        if found:
            break
    if not found:
        _p(f"  {raw} -> NOT FOUND (exact)")

_p("\nDONE")
