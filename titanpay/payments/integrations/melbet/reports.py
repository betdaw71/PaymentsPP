"""Read-only transaction report for one Melbet merchant.

The payload is the merchant's own orders: amount, currency, status, and their
commission in the operation currency. No rate, no trader fee, no requisites.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone

from merchant.kzt_settlement import uses_melbet_fiat_settlement
from merchant.tiered_mdr import effective_mdr_in
from payments.integrations.melbet.mapping import map_internal_status_to_melbet
from payments.integrations.melbet.models import MelbetTransactionSession

MAX_PERIOD = timedelta(days=31)
MAX_PAGE_SIZE = 1000
DEFAULT_PAGE_SIZE = 1000
RATE_LIMIT_PER_MINUTE = 30

CSV_COLUMNS = (
    "transaction_id",
    "order_id",
    "direction",
    "created_at",
    "amount",
    "currency",
    "status",
    "commission",
    "commission_currency",
    "method",
)


class ReportError(Exception):
    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def _parse_bound(value: str, *, end: bool) -> datetime:
    raw = (value or "").strip()
    if not raw:
        raise ReportError("date_from and date_to are required")
    if len(raw) == 10 and raw[4:5] == "-" and raw[7:8] == "-":
        try:
            day = datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=dt_timezone.utc)
        except ValueError as exc:
            raise ReportError("Invalid date") from exc
        if end:
            return day + timedelta(days=1) - timedelta(microseconds=1)
        return day
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ReportError("Invalid date") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_timezone.utc)
    return parsed.astimezone(dt_timezone.utc)


def parse_window(date_from: str, date_to: str) -> tuple[datetime, datetime]:
    start = _parse_bound(date_from, end=False)
    end = _parse_bound(date_to, end=True)
    if end < start:
        raise ReportError("date_to is before date_from")
    if end - start > MAX_PERIOD:
        raise ReportError("Period must not exceed 31 days")
    return start, end


def parse_page(raw_page, raw_limit) -> tuple[int, int]:
    try:
        page = int(raw_page or 1)
        limit = int(raw_limit or DEFAULT_PAGE_SIZE)
    except (TypeError, ValueError) as exc:
        raise ReportError("page and limit must be integers") from exc
    if page < 1:
        raise ReportError("page must be >= 1")
    if limit < 1 or limit > MAX_PAGE_SIZE:
        raise ReportError(f"limit must be from 1 to {MAX_PAGE_SIZE}")
    return page, limit


def allow_report_request(config_id) -> bool:
    """At most RATE_LIMIT_PER_MINUTE report calls per merchant per minute.

    Cache failure does not block the report.
    """
    bucket = int(timezone.now().timestamp()) // 60
    key = f"melbet-report:{config_id}:{bucket}"
    try:
        added = cache.add(key, 1, timeout=70)
        if added:
            return True
        try:
            count = cache.incr(key)
        except ValueError:
            cache.set(key, 1, timeout=70)
            return True
        return count <= RATE_LIMIT_PER_MINUTE
    except Exception:
        return True


def _money(value) -> str:
    return format(Decimal(value or 0).quantize(Decimal("0.01")), "f")


def commission_in_operation_currency(order, *, direction: str, amount) -> Decimal:
    """Merchant commission in the same currency as the operation amount.

    Fiat-settled orders already store that fee. Other orders store it in the
    settlement unit, so it is recomputed from the merchant's own percent of
    the operation amount and the rate is not used.
    """
    solution = getattr(order, "solution", None)
    if order is None or solution is None:
        return Decimal("0.00")
    payment_system = getattr(solution, "payment_system", None)
    merchant = getattr(solution, "merchant", None)
    if uses_melbet_fiat_settlement(merchant, payment_system):
        return Decimal(order.merchant_fee or 0).quantize(Decimal("0.01"))
    if direction == "deposit":
        percent = effective_mdr_in(
            solution,
            amount,
            cross_border_currency=getattr(pay, "cross_border_currency", "") or "",
        )
    else:
        percent = Decimal(getattr(solution, "mdr_out", 0) or 0)
    return (Decimal(percent) * Decimal(amount or 0) / Decimal(100)).quantize(Decimal("0.01"))


def report_row(session) -> dict | None:
    if session.pay_in_id:
        pay = session.pay_in
        direction = "deposit"
    elif session.pay_out_id:
        pay = session.pay_out
        direction = "withdrawal"
    else:
        return None
    if pay is None:
        return None
    currency = pay.currency.symbol if getattr(pay, "currency_id", None) else ""
    status_name = pay.status.name if getattr(pay, "status_id", None) and pay.status else None
    order = getattr(pay, "order", None)
    created = session.created_at
    if timezone.is_naive(created):
        created = timezone.make_aware(created, dt_timezone.utc)
    row = {
        "transaction_id": str(pay.id),
        "order_id": session.order_id,
        "direction": direction,
        "created_at": created.astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "amount": _money(pay.amount),
        "currency": currency,
        "status": map_internal_status_to_melbet(status_name) or "PENDING",
        "commission": _money(commission_in_operation_currency(order, direction=direction, amount=pay.amount)),
        "commission_currency": currency,
    }
    method = (session.melbet_method or "").strip()
    if method:
        row["method"] = method
    return row


def fetch_report_page(config, start, end, *, page: int, limit: int, direction: str | None):
    qs = MelbetTransactionSession.objects.filter(
        config=config,
        created_at__gte=start,
        created_at__lte=end,
    )
    if direction == "deposit":
        qs = qs.filter(pay_in__isnull=False)
    elif direction == "withdrawal":
        qs = qs.filter(pay_out__isnull=False)
    qs = qs.select_related(
        "pay_in__status",
        "pay_in__currency",
        "pay_in__order__solution__merchant__user",
        "pay_in__order__solution__payment_system",
        "pay_out__status",
        "pay_out__currency",
        "pay_out__order__solution__merchant__user",
        "pay_out__order__solution__payment_system",
    ).order_by("created_at", "id")
    total = qs.count()
    offset = (page - 1) * limit
    rows = []
    for session in qs[offset:offset + limit]:
        row = report_row(session)
        if row is not None:
            rows.append(row)
    return total, rows


def csv_cell(value: str) -> str:
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@"):
        return "'" + text
    return text


def render_csv(rows: list[dict]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: csv_cell(row.get(key, "")) for key in CSV_COLUMNS})
    return buffer.getvalue()
