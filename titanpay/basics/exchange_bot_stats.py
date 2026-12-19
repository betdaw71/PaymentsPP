"""Короткая статистика обменного бота по его заявкам на площадке.

Бот сам не мерчант. Заявки идут токеном из настроек бота, клиент помечается tg-<id>.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Sum, Value
from django.db.models.functions import Coalesce, TruncDay

from basics.cash_register import DEC, MSK, ZERO, money, money_str
from basics.ops_dashboard import _pct, resolve_period


def snapshot(
    *,
    token: str = "",
    preset: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    now=None,
) -> dict:
    from payments.models import PayIn
    from rest_framework.authtoken.models import Token

    start, end, kind = resolve_period(preset=preset, date_from=date_from, date_to=date_to, now=now)
    merchant_name = ""
    payins = PayIn.objects.none()
    key = (token or "").strip()
    if key:
        row = Token.objects.filter(key=key).select_related("user").first()
        merchant = getattr(getattr(row, "user", None), "merchant", None) if row is not None else None
        if merchant is not None:
            merchant_name = merchant.user.username if merchant.user_id else ""
            payins = PayIn.objects.filter(
                merchant=merchant,
                client__client_id__startswith="tg-",
                created_at__gte=start,
                created_at__lt=end,
            )

    created = payins.count()
    declined = payins.filter(status__name__in=["Declined", "Failed"]).count()
    success_qs = payins.filter(status__name="Success")
    success = success_qs.count()
    totals = success_qs.aggregate(
        usd=Coalesce(Sum("order__usd_amount"), Value(ZERO, output_field=DEC)),
        rub=Coalesce(Sum("amount"), Value(ZERO, output_field=DEC)),
    )
    clients = payins.values("client__client_id").distinct().count()

    daily_map: dict[str, Decimal] = {}
    for row in (
        success_qs.annotate(day=TruncDay("created_at", tzinfo=MSK))
        .values("day")
        .annotate(usd=Coalesce(Sum("order__usd_amount"), Value(ZERO, output_field=DEC)))
        .order_by("day")
    ):
        if not row["day"]:
            continue
        daily_map[row["day"].astimezone(MSK).date().isoformat()] = money(row["usd"])

    day_cursor = start.astimezone(MSK).date()
    end_day = (end.astimezone(MSK) - timedelta(seconds=1)).date()
    daily = []
    while day_cursor <= end_day:
        key_day = day_cursor.isoformat()
        daily.append({"date": key_day, "usd": money_str(daily_map.get(key_day, ZERO))})
        day_cursor += timedelta(days=1)

    return {
        "timezone": "Europe/Moscow",
        "preset": kind,
        "from": start.isoformat(),
        "to": end.isoformat(),
        "linked": bool(merchant_name),
        "merchant": merchant_name,
        "kpi": {
            "turnover_usd": money_str(totals["usd"]),
            "turnover_rub": money_str(totals["rub"]),
            "created": created,
            "success": success,
            "declined": declined,
            "conversion": _pct(success, created),
            "clients": clients,
        },
        "daily": daily,
    }
