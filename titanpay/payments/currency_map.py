"""Статистика pay-in по валюте и методу для схематичной карты."""
from __future__ import annotations

from decimal import Decimal

from django.db.models import Count, Q, Sum

from payments.cascade_board import scope_start

SUCCESS = "Completed"


def _pct(success, total) -> str:
    if not total:
        return "0.0"
    return f"{(Decimal(success) * Decimal(100) / Decimal(total)):.1f}"


def _money(value) -> str:
    if value is None:
        return "0.00"
    return f"{Decimal(value):.2f}"


def snapshot(*, scope: str = "today") -> dict:
    from basics.models import PaymentSystem
    from trade.models import InOrder

    scope_name, start = scope_start(scope)
    rows = (
        InOrder.objects.filter(
            creation_date__gte=start,
            solution__payment_system__currency__isnull=False,
        )
        .values(
            "solution__payment_system__currency__symbol",
            "solution__payment_system__currency__name",
            "solution__payment_system__name",
        )
        .annotate(
            orders=Count("id"),
            success=Count("id", filter=Q(status__name=SUCCESS)),
            volume=Sum("amount", filter=Q(status__name=SUCCESS)),
            volume_usd=Sum("usd_amount", filter=Q(status__name=SUCCESS)),
        )
    )

    currencies: dict[str, dict] = {}

    def bucket(symbol: str, name: str) -> dict:
        key = (symbol or "").strip().upper()
        row = currencies.get(key)
        if row is None:
            row = {
                "symbol": key,
                "name": name or key,
                "orders": 0,
                "success": 0,
                "volume": Decimal(0),
                "volume_usd": Decimal(0),
                "methods": {},
            }
            currencies[key] = row
        elif name and row["name"] == row["symbol"]:
            row["name"] = name
        return row

    for system in PaymentSystem.objects.select_related("currency").exclude(currency__isnull=True):
        symbol = (system.currency.symbol or "").strip().upper()
        if not symbol:
            continue
        cell = bucket(symbol, system.currency.name)
        cell["methods"].setdefault(
            system.name,
            {"name": system.name, "orders": 0, "success": 0, "volume": Decimal(0), "volume_usd": Decimal(0)},
        )

    for row in rows:
        symbol = (row["solution__payment_system__currency__symbol"] or "").strip().upper()
        if not symbol:
            continue
        cell = bucket(symbol, row["solution__payment_system__currency__name"] or symbol)
        method_name = row["solution__payment_system__name"] or "—"
        method = cell["methods"].setdefault(
            method_name,
            {"name": method_name, "orders": 0, "success": 0, "volume": Decimal(0), "volume_usd": Decimal(0)},
        )
        orders = row["orders"] or 0
        success = row["success"] or 0
        volume = Decimal(row["volume"] or 0)
        volume_usd = Decimal(row["volume_usd"] or 0)
        method["orders"] += orders
        method["success"] += success
        method["volume"] += volume
        method["volume_usd"] += volume_usd
        cell["orders"] += orders
        cell["success"] += success
        cell["volume"] += volume
        cell["volume_usd"] += volume_usd

    payload = []
    for cell in currencies.values():
        methods = []
        for method in cell["methods"].values():
            methods.append(
                {
                    "name": method["name"],
                    "orders": method["orders"],
                    "success": method["success"],
                    "conversion": _pct(method["success"], method["orders"]),
                    "volume": _money(method["volume"]),
                    "volume_usd": _money(method["volume_usd"]),
                }
            )
        methods.sort(key=lambda item: (-item["orders"], item["name"]))
        payload.append(
            {
                "symbol": cell["symbol"],
                "name": cell["name"],
                "orders": cell["orders"],
                "success": cell["success"],
                "conversion": _pct(cell["success"], cell["orders"]),
                "volume": _money(cell["volume"]),
                "volume_usd": _money(cell["volume_usd"]),
                "methods": methods,
            }
        )
    payload.sort(key=lambda item: (-Decimal(item["volume_usd"]), -item["orders"], item["symbol"]))
    return {"scope": scope_name, "currencies": payload}
