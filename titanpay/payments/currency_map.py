"""Статистика pay-in по валюте и методу для карты: итоги, статусы, мерчанты, провайдеры."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal

from django.db.models import Count, Q, Sum

from payments.cascade_board import scope_start

SUCCESS = "Completed"
TOP = 10
NO_PROVIDER = "без реквизита"


def _pct(success, total) -> str:
    if not total:
        return "0.0"
    return f"{(Decimal(success) * Decimal(100) / Decimal(total)):.1f}"


def _money(value) -> str:
    return f"{Decimal(value or 0):.2f}"


class _Agg:
    def __init__(self):
        self.orders = 0
        self.success = 0
        self.volume = Decimal(0)
        self.volume_usd = Decimal(0)
        self.statuses = Counter()
        self.merchants: dict[str, list] = {}
        self.providers: dict[str, list] = {}

    def add_status(self, status, orders, volume, volume_usd):
        self.orders += orders
        self.statuses[status or "—"] += orders
        if status == SUCCESS:
            self.success += orders
            self.volume += volume
            self.volume_usd += volume_usd

    @staticmethod
    def _merge(target: dict, name, orders, success, volume):
        row = target.setdefault(name, [0, 0, Decimal(0)])
        row[0] += orders
        row[1] += success
        row[2] += volume

    def add_merchant(self, name, orders, success, volume):
        self._merge(self.merchants, name, orders, success, volume)

    def add_provider(self, name, orders, success, volume):
        self._merge(self.providers, name, orders, success, volume)

    @staticmethod
    def _top(source: dict) -> list:
        rows = [
            {
                "name": name,
                "orders": orders,
                "success": success,
                "conversion": _pct(success, orders),
                "volume": _money(volume),
            }
            for name, (orders, success, volume) in source.items()
        ]
        rows.sort(key=lambda row: (-Decimal(row["volume"]), -row["orders"], row["name"]))
        return rows[:TOP]

    def dump(self) -> dict:
        failed = self.orders - self.success
        return {
            "orders": self.orders,
            "success": self.success,
            "failed": failed,
            "conversion": _pct(self.success, self.orders),
            "volume": _money(self.volume),
            "volume_usd": _money(self.volume_usd),
            "avg_check": _money(self.volume / self.success) if self.success else "0.00",
            "statuses": [
                {"name": name, "count": count}
                for name, count in sorted(self.statuses.items(), key=lambda item: (-item[1], item[0]))
            ],
            "merchants": self._top(self.merchants),
            "providers": self._top(self.providers),
        }


def snapshot(*, scope: str = "today", merchant_ids=None, team_ids=None) -> dict:
    from basics.models import PaymentSystem
    from trade.models import InOrder

    scope_name, start = scope_start(scope)
    base = InOrder.objects.filter(
        creation_date__gte=start,
        solution__payment_system__currency__isnull=False,
    )
    if merchant_ids is not None or team_ids is not None:
        pool = Q()
        has_pool = False
        if merchant_ids:
            pool |= Q(solution__merchant_id__in=list(merchant_ids))
            has_pool = True
        if team_ids:
            pool |= Q(payment_details__group__trader__team_id__in=list(team_ids))
            has_pool = True
        base = base.filter(pool) if has_pool else base.none()
    sym = "solution__payment_system__currency__symbol"
    cur_name = "solution__payment_system__currency__name"
    ps_name = "solution__payment_system__name"

    cells: dict[str, dict] = {}

    def cell(symbol: str, name: str) -> dict:
        key = (symbol or "").strip().upper()
        row = cells.get(key)
        if row is None:
            row = {"symbol": key, "name": name or key, "total": _Agg(), "methods": {}}
            cells[key] = row
        return row

    def method(symbol: str, name: str, ps: str) -> tuple[_Agg, _Agg]:
        row = cell(symbol, name)
        return row["total"], row["methods"].setdefault(ps or "—", _Agg())

    catalog = PaymentSystem.objects.select_related("currency").exclude(currency__isnull=True)
    if merchant_ids is not None or team_ids is not None:
        from basics.models import PaymentDetailsGroup, TraderTeamRates
        from merchant.models import MerchantSolution

        allowed = set()
        if merchant_ids:
            allowed.update(
                MerchantSolution.objects.filter(merchant_id__in=list(merchant_ids)).values_list("payment_system_id", flat=True)
            )
        if team_ids:
            allowed.update(
                PaymentDetailsGroup.objects.filter(trader__team_id__in=list(team_ids)).values_list("payment_system_id", flat=True)
            )
            allowed.update(
                TraderTeamRates.objects.filter(team_id__in=list(team_ids)).values_list("payment_system_id", flat=True)
            )
        catalog = catalog.filter(id__in=allowed)
    for system in catalog:
        symbol = (system.currency.symbol or "").strip().upper()
        if symbol:
            method(symbol, system.currency.name, system.name)

    for row in base.values(sym, cur_name, ps_name, "status__name").annotate(
        orders=Count("id"),
        volume=Sum("amount"),
        volume_usd=Sum("usd_amount"),
    ):
        total, one = method(row[sym], row[cur_name], row[ps_name])
        for agg in (total, one):
            agg.add_status(
                row["status__name"],
                row["orders"] or 0,
                Decimal(row["volume"] or 0),
                Decimal(row["volume_usd"] or 0),
            )

    success_q = Q(status__name=SUCCESS)
    for row in base.values(sym, cur_name, ps_name, "solution__merchant__user__username").annotate(
        orders=Count("id"),
        success=Count("id", filter=success_q),
        volume=Sum("amount", filter=success_q),
    ):
        total, one = method(row[sym], row[cur_name], row[ps_name])
        name = row["solution__merchant__user__username"] or "—"
        for agg in (total, one):
            agg.add_merchant(name, row["orders"] or 0, row["success"] or 0, Decimal(row["volume"] or 0))

    provider = "payment_details__group__trader__user__username"
    for row in base.values(sym, cur_name, ps_name, provider).annotate(
        orders=Count("id"),
        success=Count("id", filter=success_q),
        volume=Sum("amount", filter=success_q),
    ):
        total, one = method(row[sym], row[cur_name], row[ps_name])
        name = row[provider] or NO_PROVIDER
        for agg in (total, one):
            agg.add_provider(name, row["orders"] or 0, row["success"] or 0, Decimal(row["volume"] or 0))

    payload = []
    for item in cells.values():
        methods = []
        for name, agg in item["methods"].items():
            data = agg.dump()
            data["name"] = name
            methods.append(data)
        methods.sort(key=lambda data: (-data["orders"], data["name"]))
        data = item["total"].dump()
        data.update({"symbol": item["symbol"], "name": item["name"], "methods": methods})
        payload.append(data)
    payload.sort(key=lambda data: (-Decimal(data["volume_usd"]), -data["orders"], data["symbol"]))
    return {"scope": scope_name, "currencies": payload}
