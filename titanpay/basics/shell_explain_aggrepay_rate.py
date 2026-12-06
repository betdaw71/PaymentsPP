"""Почему курс Aggrepay разошёлся с их ожиданием, и что из этого попало в курсовую кассы.

Только чтение.

  docker compose exec -T -e PAYIN_ID=9e0f8864-ec6a-4f58-b45b-49c020084b39 \\
    app python manage.py shell < titanpay/basics/shell_explain_aggrepay_rate.py

Вчера по Москве (можно другой день):
  DAY=2026-12-06 docker compose exec -T -e DAY=2026-12-06 \\
    app python manage.py shell < titanpay/basics/shell_explain_aggrepay_rate.py
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from payments.models import PayIn
from trade.models import InOrder

MSK = ZoneInfo("Europe/Moscow")
PAYIN_ID = (os.environ.get("PAYIN_ID") or "9e0f8864-ec6a-4f58-b45b-49c020084b39").strip()
DAY = (os.environ.get("DAY") or "").strip()


def _d(raw) -> Decimal:
    return Decimal(str(raw or 0))


def _implied(amount, usd) -> Decimal | None:
    amount = _d(amount)
    usd = _d(usd)
    if amount <= 0 or usd <= 0:
        return None
    return amount / usd


def explain_payin(payin_id: str) -> None:
    pay_in = (
        PayIn.objects.select_related(
            "merchant__user",
            "payment_system",
            "order__solution__payment_system",
            "order__payment_details__group__trader__user",
        )
        .filter(id=payin_id)
        .first()
    )
    print(f"=== pay-in {payin_id} ===")
    if pay_in is None:
        print("FAIL: pay-in not found")
        return
    order = pay_in.order
    merchant = getattr(getattr(pay_in.merchant, "user", None), "username", None)
    ps = pay_in.payment_system
    print(f"merchant={merchant} ps={getattr(ps, 'name', None)} amount={pay_in.amount} status={pay_in.status}")
    if order is None:
        print("no in-order")
        return
    trader = None
    detail = order.payment_details
    if detail is not None and detail.group_id and detail.group.trader_id:
        trader = detail.group.trader.user.username
    implied = _implied(order.amount, order.usd_amount)
    psp_implied = _implied(order.amount, order.psp_usd_amount)
    print(
        f"trader={trader} recalculated={order.recalculated}\n"
        f"  merchant_rate={order.merchant_rate}  usd_amount={order.usd_amount}  implied={implied}\n"
        f"  psp_rate={order.psp_rate}  psp_usd={order.psp_usd_amount}  psp_implied={psp_implied}\n"
        f"  ps.usdt_exchange_rate={getattr(ps, 'usdt_exchange_rate', None)}"
    )
    if implied and order.merchant_rate and _d(order.merchant_rate) > 0:
        gap = (implied - _d(order.merchant_rate)) / _d(order.merchant_rate)
        print(f"  implied vs stored merchant_rate: {gap * 100:.3f}%")
    if implied and psp_implied and implied > 0:
        fx = (_d(order.psp_usd_amount) - _d(order.usd_amount))
        print(f"  fx on this order (psp_usd - merchant_usd) = {fx}")


def explain_day(day: str) -> None:
    start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=MSK)
    end = start + timedelta(days=1)
    qs = InOrder.objects.filter(
        status__name="Completed",
        completion_date__gte=start,
        completion_date__lt=end,
        solution__payment_system__currency__symbol="KZT",
        amount__gt=0,
        usd_amount__gt=0,
    )
    wide = 0
    fx = Decimal("0")
    turnover = Decimal("0")
    n = 0
    for order in qs.iterator(chunk_size=500):
        n += 1
        usd = _d(order.usd_amount)
        psp = _d(order.psp_usd_amount) if _d(order.psp_usd_amount) > 0 else usd
        turnover += usd
        fx += psp - usd
        implied = order.amount / usd
        stored = _d(order.merchant_rate)
        base = stored if stored > 0 else implied
        if base > 0 and abs(implied - base) / base > Decimal("0.04"):
            wide += 1
        elif stored > 0 and psp > 0:
            psp_rate = order.amount / psp
            if abs(stored - psp_rate) / stored > Decimal("0.04"):
                wide += 1
    print(f"=== KZT completed {day} MSK ===")
    print(f"orders={n} turnover_usd={turnover:.2f} payin_fx={fx:.2f}")
    if turnover > 0:
        print(f"fx / turnover = {fx * 100 / turnover:.2f}%")
    print(f"orders where merchant and psp rates diverge by more than 4%: {wide}")
    print("Обычный разрыв xe+5 против xe+3 — около 2%. Сильно больше — курс мерчанта и курс PSP взяты из разных источников.")


explain_payin(PAYIN_ID)
day = DAY
if not day:
    day = (datetime.now(MSK) - timedelta(days=1)).date().isoformat()
explain_day(day)
