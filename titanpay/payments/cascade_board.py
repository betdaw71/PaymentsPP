"""Каскад pay-in: порядок провайдеров на платёжную систему и оверрайд мерчанта.

Сохранённый список заменяет env-каскад. Пока записи нет — роутинг как раньше.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

MSK = ZoneInfo("Europe/Moscow")
SCOPES = ("today", "24h", "7d", "30d")
SUCCESS = "Completed"


def _as_uuid(value):
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def scope_start(scope: str):
    name = (scope or "today").strip().lower()
    if name not in SCOPES:
        name = "today"
    now = timezone.now()
    if name == "24h":
        return name, now - timedelta(hours=24)
    if name == "7d":
        return name, now - timedelta(days=7)
    if name == "30d":
        return name, now - timedelta(days=30)
    local = now.astimezone(MSK).replace(hour=0, minute=0, second=0, microsecond=0)
    return "today", local


def _payment_system(ps_ref):
    """Платёжная система по id (uuid). Имя неоднозначно: C2C есть на каждой валюте."""
    from basics.models import PaymentSystem

    ps_id = _as_uuid(ps_ref)
    if ps_id is None:
        return None
    return PaymentSystem.objects.select_related("currency").filter(id=ps_id).first()


def _merchant(username: str):
    from merchant.models import Merchant

    name = (username or "").strip()
    if not name:
        return None
    return Merchant.objects.select_related("user").filter(user__username__iexact=name).first()


def _cascade_row(payment_system, merchant):
    from payments.models import RoutingCascade

    qs = RoutingCascade.objects.filter(payment_system=payment_system)
    if merchant is not None:
        own = qs.filter(merchant=merchant).first()
        if own is not None:
            return own, "merchant"
    default = qs.filter(merchant__isnull=True).first()
    if default is not None:
        return default, "default"
    return None, "rules"


def slot_positions(payment_system, merchant):
    """(trader_id → position, team_id → position) или None, если каскад не сохранён."""
    ps_id = _as_uuid(getattr(payment_system, "pk", None) or getattr(payment_system, "id", None))
    if ps_id is None:
        return None
    from payments.models import RoutingCascade

    qs = RoutingCascade.objects.filter(payment_system_id=ps_id)
    cascade = None
    if merchant is not None:
        merchant_id = getattr(merchant, "pk", None) or getattr(merchant, "id", None)
        if merchant_id is not None:
            cascade = qs.filter(merchant_id=merchant_id).first()
    if cascade is None:
        cascade = qs.filter(merchant__isnull=True).first()
    if cascade is None:
        return None
    rows = list(cascade.slots.order_by("position").values_list("trader_id", "team_id", "position"))
    traders = {}
    teams = {}
    for trader_id, team_id, position in rows:
        if trader_id:
            traders[trader_id] = position
        elif team_id:
            teams[team_id] = position
    if not traders and not teams:
        return None
    return traders, teams


def saved_cascade_active(merchant, payment_system) -> bool:
    return slot_positions(payment_system, merchant) is not None


def order_groups_by_positions(groups, trader_positions, team_positions=None) -> list:
    from payments.psp_payin import is_psp_trader

    team_positions = team_positions or {}
    ranked = []
    for index, group in enumerate(groups):
        trader = getattr(group, "trader", None)
        trader_id = getattr(group, "trader_id", None)
        team_id = getattr(trader, "team_id", None) if trader is not None else None
        if trader_id in trader_positions:
            position = trader_positions[trader_id]
        elif team_id in team_positions and not is_psp_trader(trader):
            position = team_positions[team_id]
        else:
            continue
        user = getattr(trader, "user", None)
        username = (getattr(user, "username", None) or "")
        ranked.append((position, username.lower(), index, group))
    ranked.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in ranked]


def _is_c2ckzt_payment_system(payment_system) -> bool:
    from django.conf import settings

    name = (getattr(payment_system, "name", None) or "").strip().upper()
    expected = (getattr(settings, "C2CKZT_NAME", None) or "C2CKZT").strip().upper()
    return bool(name) and name == expected


def _astrum_transgran_username() -> str:
    from payments.astrum_client import astrum_trader_username

    return (astrum_trader_username() or "astrum_kzt").strip().lower() or "astrum_kzt"


def _group_username(group) -> str:
    trader = getattr(group, "trader", None)
    user = getattr(trader, "user", None) if trader is not None else None
    return (getattr(user, "username", None) or "").strip().lower()


def keep_c2ckzt_astrum(ordered, groups, payment_system):
    """C2CKZT always polls astrum_kzt when that group is still a candidate.

    A saved cascade drops every provider that is not in its slots, so the
    Astrum pay-in request never goes out. Keep the saved order and append
    astrum_kzt at the end. Other methods still route only the listed slots.
    """
    if not _is_c2ckzt_payment_system(payment_system):
        return list(ordered)
    want = _astrum_transgran_username()
    seen = {id(group) for group in ordered}
    extra = []
    for group in groups:
        if id(group) in seen:
            continue
        if _group_username(group) != want:
            continue
        extra.append(group)
        seen.add(id(group))
    if not extra:
        return list(ordered)
    return list(ordered) + extra


def c2ckzt_astrum_provider_groups(payment_system):
    """Active astrum_kzt groups on this C2CKZT payment system."""
    from basics.models import PaymentDetailsGroup

    if not _is_c2ckzt_payment_system(payment_system):
        return PaymentDetailsGroup.objects.none()
    want = _astrum_transgran_username()
    qs = PaymentDetailsGroup.objects.filter(
        trader__user__username__iexact=want,
        status=1,
        in_active=True,
        work_type="by_card",
        trader__blocked=False,
    )
    ps_id = getattr(payment_system, "id", None) or getattr(payment_system, "pk", None)
    if ps_id:
        qs = qs.filter(payment_system_id=ps_id)
    return qs


def _fynzah_username() -> str:
    from payments.fynzah_client import fynzah_trader_username

    return (fynzah_trader_username() or "fynzah").strip().lower() or "fynzah"


def c2ckzt_fynzah_provider_groups(payment_system):
    """Active Fynzah groups on this C2CKZT payment system."""
    from basics.models import PaymentDetailsGroup

    if not _is_c2ckzt_payment_system(payment_system):
        return PaymentDetailsGroup.objects.none()
    qs = PaymentDetailsGroup.objects.filter(
        trader__user__username__iexact=_fynzah_username(),
        status=1,
        in_active=True,
        work_type="by_card",
        trader__blocked=False,
    )
    ps_id = getattr(payment_system, "id", None) or getattr(payment_system, "pk", None)
    if ps_id:
        qs = qs.filter(payment_system_id=ps_id)
    return qs


def include_c2ckzt_fynzah_groups(groups, payment_system):
    """Make sure the C2CKZT candidate list still contains Fynzah."""
    groups = list(groups)
    if not _is_c2ckzt_payment_system(payment_system):
        return groups
    have = {
        getattr(group, "id", None) or getattr(group, "pk", None)
        for group in groups
    }
    extra = c2ckzt_fynzah_provider_groups(payment_system).select_related(
        "trader",
        "trader__user",
        "trader__team",
        "trader__balance_usdt",
        "payment_system",
    )
    for group in extra:
        gid = getattr(group, "id", None) or getattr(group, "pk", None)
        if gid in have:
            continue
        groups.append(group)
        have.add(gid)
    return groups


def put_c2ckzt_fynzah_first(ordered, groups, payment_system, merchant=None):
    """C2CKZT asks Fynzah before the rest of the cascade.

    pipaym stays on astrum_kzt only. A saved cascade that omitted Fynzah
    still polls him first when his group is a candidate.
    """
    ordered = list(ordered)
    if not _is_c2ckzt_payment_system(payment_system):
        return ordered
    if merchant is not None:
        from payments.psp_payin import pipaym_c2ckzt_asterisk_only

        if pipaym_c2ckzt_asterisk_only(merchant, payment_system):
            return ordered
    want = _fynzah_username()
    front = [group for group in ordered if _group_username(group) == want]
    seen = {id(group) for group in front}
    if not front:
        for group in groups:
            if id(group) in seen or _group_username(group) != want:
                continue
            front.append(group)
            seen.add(id(group))
    if not front:
        return ordered
    rest = [group for group in ordered if _group_username(group) != want]
    return front + rest


def include_c2ckzt_astrum_groups(groups, payment_system):
    """Make sure the C2CKZT candidate list still contains astrum_kzt."""
    groups = list(groups)
    if not _is_c2ckzt_payment_system(payment_system):
        return groups
    have = {
        getattr(group, "id", None) or getattr(group, "pk", None)
        for group in groups
    }
    extra = c2ckzt_astrum_provider_groups(payment_system).select_related(
        "trader",
        "trader__user",
        "trader__team",
        "trader__balance_usdt",
        "payment_system",
    )
    for group in extra:
        gid = getattr(group, "id", None) or getattr(group, "pk", None)
        if gid in have:
            continue
        groups.append(group)
        have.add(gid)
    return groups


def apply_saved_cascade(groups, merchant, payment_system):
    found = slot_positions(payment_system, merchant)
    if found is None:
        return None
    trader_positions, team_positions = found
    ordered = order_groups_by_positions(groups, trader_positions, team_positions)
    kept = keep_c2ckzt_astrum(ordered, groups, payment_system)
    return put_c2ckzt_fynzah_first(kept, groups, payment_system, merchant=merchant)


def _pct(success, total) -> str:
    if not total:
        return "0.0"
    return f"{(Decimal(success) * Decimal(100) / Decimal(total)):.1f}"


def _money(value) -> str:
    if value is None:
        return "0.00"
    return f"{Decimal(value):.2f}"


def _provider_rate(trader, payment_system_id, rate_map) -> str | None:
    team_id = getattr(trader, "team_id", None)
    if team_id and (team_id, payment_system_id) in rate_map:
        return f"{rate_map[(team_id, payment_system_id)]:.2f}"
    team = getattr(trader, "team", None)
    if team is not None and team.rate_in is not None:
        return f"{team.rate_in:.2f}"
    return None


def _stats_by_trader(payment_system, merchant, start, merchant_ids=None) -> dict:
    from trade.models import InOrder

    qs = InOrder.objects.filter(
        solution__payment_system=payment_system,
        creation_date__gte=start,
        payment_details__group__trader_id__isnull=False,
    )
    if merchant is not None:
        qs = qs.filter(solution__merchant=merchant)
    elif merchant_ids is not None:
        qs = qs.filter(solution__merchant_id__in=list(merchant_ids))
    rows = qs.values("payment_details__group__trader_id").annotate(
        orders=Count("id"),
        success=Count("id", filter=Q(status__name=SUCCESS)),
        volume=Sum("amount", filter=Q(status__name=SUCCESS)),
    )
    return {
        row["payment_details__group__trader_id"]: row
        for row in rows
    }


def _merchant_stats(payment_system, start, merchant_ids=None) -> dict:
    from trade.models import InOrder

    orders = InOrder.objects.filter(solution__payment_system=payment_system, creation_date__gte=start)
    if merchant_ids is not None:
        orders = orders.filter(solution__merchant_id__in=list(merchant_ids))
    rows = (
        orders
        .values("solution__merchant_id")
        .annotate(
            orders=Count("id"),
            success=Count("id", filter=Q(status__name=SUCCESS)),
            volume=Sum("amount", filter=Q(status__name=SUCCESS)),
        )
    )
    return {row["solution__merchant_id"]: row for row in rows}


def _live_steps(payment_system, merchant):
    from basics.models import PaymentDetailsGroup
    from payments.psp_payin import is_psp_trader, sort_groups_for_routing

    groups = list(
        PaymentDetailsGroup.objects.filter(
            payment_system=payment_system,
            status=1,
            in_active=True,
        ).select_related("trader", "trader__user", "trader__team")
    )
    ordered = sort_groups_for_routing(groups, merchant=merchant, payment_system=payment_system)
    steps = []
    seen = set()
    for group in ordered:
        trader = group.trader
        if trader is None:
            continue
        if is_psp_trader(trader):
            key = ("psp", trader.id)
            step = ("psp", trader)
        elif trader.team_id and trader.team is not None:
            key = ("team", trader.team_id)
            step = ("team", trader.team)
        else:
            key = ("human", trader.id)
            step = ("human", trader)
        if key in seen:
            continue
        seen.add(key)
        steps.append(step)
    return steps


def board(
    *,
    ps_id: str = "",
    currency: str = "",
    merchant_username: str = "",
    scope: str = "today",
    merchant_ids=None,
    team_ids=None,
) -> dict:
    from basics.models import PaymentDetailsGroup, PaymentSystem, TraderTeamRates
    from merchant.models import MerchantSolution
    from payments.psp_payin import is_psp_trader

    scope_name, start = scope_start(scope)
    systems = list(
        PaymentSystem.objects.filter(in_on=True)
        .select_related("currency")
        .order_by("name")
    )
    extra_ids = set(
        PaymentDetailsGroup.objects.exclude(payment_system_id__isnull=True)
        .values_list("payment_system_id", flat=True)
        .distinct()
    )
    known = {system.id for system in systems}
    if extra_ids - known:
        systems += list(
            PaymentSystem.objects.filter(id__in=extra_ids - known)
            .select_related("currency")
            .order_by("name")
        )

    scoped = merchant_ids is not None or team_ids is not None
    allowed_teams = set(team_ids or [])
    if scoped:
        allowed_ps = set()
        if merchant_ids:
            allowed_ps.update(
                MerchantSolution.objects.filter(merchant_id__in=list(merchant_ids)).values_list("payment_system_id", flat=True)
            )
        if team_ids:
            allowed_ps.update(
                PaymentDetailsGroup.objects.filter(trader__team_id__in=list(team_ids)).values_list("payment_system_id", flat=True)
            )
            allowed_ps.update(
                TraderTeamRates.objects.filter(team_id__in=list(team_ids)).values_list("payment_system_id", flat=True)
            )
        missing = allowed_ps - {system.id for system in systems}
        if missing:
            systems += list(
                PaymentSystem.objects.filter(id__in=missing).select_related("currency").order_by("name")
            )
        systems = [system for system in systems if system.id in allowed_ps]

    def symbol_of(system) -> str:
        return ((system.currency.symbol if system.currency_id and system.currency else "") or "").strip().upper()

    currency_rows = {}
    for system in systems:
        symbol = symbol_of(system)
        if not symbol or symbol in currency_rows:
            continue
        currency_rows[symbol] = {"symbol": symbol, "name": system.currency.name or symbol}
    currency_list = sorted(currency_rows.values(), key=lambda row: row["symbol"])

    selected = _payment_system(ps_id) if ps_id else None
    wanted = (currency or "").strip().upper()
    if selected is not None and not wanted:
        wanted = symbol_of(selected)
    if not wanted and currency_list:
        wanted = currency_list[0]["symbol"]
    in_currency = sorted(
        (system for system in systems if symbol_of(system) == wanted),
        key=lambda system: system.name,
    )
    ps = selected if selected is not None and symbol_of(selected) == wanted else None
    if ps is None and in_currency:
        ps = in_currency[0]

    payload = {
        "scope": scope_name,
        "currencies": currency_list,
        "currency": wanted,
        "payment_systems": [
            {
                "id": str(system.id),
                "name": system.name,
                "currency_symbol": symbol_of(system),
            }
            for system in in_currency
        ],
        "payment_system": ps.name if ps else "",
        "payment_system_id": str(ps.id) if ps else "",
        "mode": "default",
        "source": "rules",
        "saved": False,
        "merchants": [],
        "slots": [],
        "pool": [],
    }
    if ps is None:
        return payload

    merchant = _merchant(merchant_username) if merchant_username else None
    if merchant_username and merchant is None:
        raise ValidationError({"merchant": "Мерчант не найден"})

    cascade, source = _cascade_row(ps, merchant)
    payload["mode"] = "merchant" if merchant is not None else "default"
    payload["source"] = source
    payload["saved"] = source == ("merchant" if merchant is not None else "default")
    payload["merchant"] = merchant.user.username if merchant is not None else ""

    rate_map = {
        (row.team_id, row.payment_system_id): row.mdr_in
        for row in TraderTeamRates.objects.filter(payment_system=ps)
    }
    trader_stats = _stats_by_trader(ps, merchant, start, merchant_ids=merchant_ids)
    merchant_stats = _merchant_stats(ps, start, merchant_ids=merchant_ids)

    solutions = MerchantSolution.objects.filter(payment_system=ps, status=1).select_related("merchant__user")
    if merchant_ids is not None:
        solutions = solutions.filter(merchant_id__in=list(merchant_ids))
    by_merchant = {}
    for solution in solutions:
        row = by_merchant.setdefault(
            solution.merchant_id,
            {
                "id": str(solution.merchant_id),
                "username": solution.merchant.user.username,
                "mdr_in": None,
                "mdr_in_ftd": None,
                "orders": 0,
                "success": 0,
                "conversion": "0.0",
                "volume": "0.00",
                "has_override": False,
            },
        )
        if solution.ftd:
            row["mdr_in_ftd"] = f"{solution.mdr_in:.2f}"
        else:
            row["mdr_in"] = f"{solution.mdr_in:.2f}"
    from payments.models import RoutingCascade

    override_ids = set(
        RoutingCascade.objects.filter(payment_system=ps, merchant_id__isnull=False).values_list("merchant_id", flat=True)
    )
    for merchant_id, row in by_merchant.items():
        stat = merchant_stats.get(merchant_id) or {}
        orders = stat.get("orders") or 0
        success = stat.get("success") or 0
        row["orders"] = orders
        row["success"] = success
        row["conversion"] = _pct(success, orders)
        row["volume"] = _money(stat.get("volume"))
        row["has_override"] = merchant_id in override_ids
    payload["merchants"] = sorted(by_merchant.values(), key=lambda row: (-row["orders"], row["username"].lower()))

    groups = list(
        PaymentDetailsGroup.objects.filter(payment_system=ps)
        .select_related("trader", "trader__user", "trader__team")
    )
    if team_ids is not None:
        groups = [
            group for group in groups
            if group.trader_id and group.trader is not None and group.trader.team_id in allowed_teams
        ]
    active_trader_ids = {
        group.trader_id
        for group in groups
        if group.trader_id and group.status == 1 and group.in_active
    }
    active_team_ids = {
        group.trader.team_id
        for group in groups
        if group.trader_id and group.trader and group.trader.team_id and group.status == 1 and group.in_active
        and not is_psp_trader(group.trader)
    }
    catalog = {}
    for group in groups:
        trader = group.trader
        if trader is None:
            continue
        if is_psp_trader(trader):
            catalog[("psp", trader.id)] = trader
        elif trader.team_id and trader.team is not None:
            catalog[("team", trader.team_id)] = trader.team
        else:
            catalog[("human", trader.id)] = trader

    # Teams with rates but no PaymentDetailsGroup yet (e.g. cryptohub after clone
    # without requisites) must still appear in the cascade pool so staff can order them.
    rate_teams = (
        TraderTeamRates.objects.filter(payment_system=ps)
        .exclude(team_id__isnull=True)
        .select_related("team")
    )
    if team_ids is not None:
        rate_teams = rate_teams.filter(team_id__in=list(allowed_teams))
    for rate in rate_teams:
        team = rate.team
        if team is None:
            continue
        catalog.setdefault(("team", team.id), team)

    if cascade is not None and source != "rules":
        ordered_steps = []
        for slot in cascade.slots.select_related(
            "trader", "trader__user", "trader__team", "team"
        ).order_by("position"):
            if slot.trader_id and slot.trader is not None:
                kind = "psp" if is_psp_trader(slot.trader) else "human"
                ordered_steps.append((kind, slot.trader))
                catalog[(kind, slot.trader_id)] = slot.trader
            elif slot.team_id and slot.team is not None:
                ordered_steps.append(("team", slot.team))
                catalog[("team", slot.team_id)] = slot.team
    else:
        ordered_steps = _live_steps(ps, merchant)

    team_traders = {}
    for group in groups:
        trader = group.trader
        if trader is None or is_psp_trader(trader) or not trader.team_id:
            continue
        team_traders.setdefault(trader.team_id, set()).add(trader.id)

    def summed(trader_ids):
        orders = success = 0
        volume = Decimal(0)
        for trader_id in trader_ids:
            stat = trader_stats.get(trader_id) or {}
            orders += stat.get("orders") or 0
            success += stat.get("success") or 0
            volume += Decimal(stat.get("volume") or 0)
        return orders, success, volume

    def slot_row(kind, obj):
        if kind == "team":
            orders, success, volume = summed(team_traders.get(obj.id, ()))
            rate = rate_map.get((obj.id, ps.id))
            return {
                "kind": "team",
                "id": str(obj.id),
                "username": obj.name,
                "team": obj.name,
                "rate": f"{rate:.2f}" if rate is not None else (f"{obj.rate_in:.2f}" if obj.rate_in is not None else None),
                "active": obj.id in active_team_ids,
                "orders": orders,
                "success": success,
                "conversion": _pct(success, orders),
                "volume": _money(volume),
            }
        stat = trader_stats.get(obj.id) or {}
        orders = stat.get("orders") or 0
        success = stat.get("success") or 0
        return {
            "kind": "psp" if kind == "psp" else "human",
            "id": str(obj.id),
            "username": obj.user.username if obj.user_id else "",
            "team": obj.team.name if obj.team_id and obj.team else "",
            "rate": _provider_rate(obj, ps.id, rate_map),
            "active": obj.id in active_trader_ids,
            "orders": orders,
            "success": success,
            "conversion": _pct(success, orders),
            "volume": _money(stat.get("volume")),
        }

    def in_pool(kind, obj) -> bool:
        if team_ids is None or obj is None:
            return obj is not None
        if kind == "team":
            return obj.id in allowed_teams
        return getattr(obj, "team_id", None) in allowed_teams

    used = set()
    slots = []
    for kind, obj in ordered_steps:
        if not in_pool(kind, obj):
            continue
        key = (kind if kind == "team" else kind, obj.id)
        if key in used:
            continue
        used.add(key)
        row = slot_row(kind, obj)
        row["position"] = len(slots) + 1
        slots.append(row)
    payload["slots"] = slots

    pool = []
    for key, obj in catalog.items():
        if key in used or not in_pool(key[0], obj):
            continue
        row = slot_row(key[0], obj)
        row["position"] = 0
        pool.append(row)
    pool.sort(key=lambda row: (row["kind"] == "team", row["username"].lower()))
    payload["pool"] = pool
    return payload


@transaction.atomic
def save_cascade(*, ps_id: str, merchant_username: str = "", items: list | None = None) -> dict:
    from payments.models import RoutingCascade, RoutingCascadeSlot
    from basics.models import Trader, TraderTeam

    ps = _payment_system(ps_id)
    if ps is None:
        raise ValidationError({"payment_system": "Платёжная система не найдена"})
    merchant = None
    if (merchant_username or "").strip():
        merchant = _merchant(merchant_username)
        if merchant is None:
            raise ValidationError({"merchant": "Мерчант не найден"})
    parsed = []
    seen = set()
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        kind = str(raw.get("kind") or "").strip().lower()
        item_id = _as_uuid(raw.get("id"))
        if kind not in {"psp", "human", "team"} or item_id is None:
            continue
        key = (kind, item_id)
        if key in seen:
            continue
        seen.add(key)
        parsed.append(key)
    if not parsed:
        raise ValidationError({"items": "В каскаде должен быть хотя бы один провайдер"})
    trader_ids = [item_id for kind, item_id in parsed if kind in {"psp", "human"}]
    team_ids = [item_id for kind, item_id in parsed if kind == "team"]
    traders = {row.id: row for row in Trader.objects.filter(id__in=trader_ids)}
    teams = {row.id: row for row in TraderTeam.objects.filter(id__in=team_ids)}
    missing = [str(item_id) for item_id in trader_ids if item_id not in traders]
    missing += [str(item_id) for item_id in team_ids if item_id not in teams]
    if missing:
        raise ValidationError({"items": f"Не найдены: {', '.join(missing)}"})

    cascade = RoutingCascade.objects.filter(payment_system=ps, merchant=merchant).first()
    if cascade is None:
        cascade = RoutingCascade.objects.create(payment_system=ps, merchant=merchant)
    cascade.slots.all().delete()
    slots = []
    for index, (kind, item_id) in enumerate(parsed, start=1):
        if kind == "team":
            slots.append(RoutingCascadeSlot(cascade=cascade, team=teams[item_id], position=index))
        else:
            slots.append(RoutingCascadeSlot(cascade=cascade, trader=traders[item_id], position=index))
    RoutingCascadeSlot.objects.bulk_create(slots)
    RoutingCascade.objects.filter(pk=cascade.pk).update(updated_at=timezone.now())
    return {"ok": True, "payment_system": ps.name, "merchant": merchant.user.username if merchant else ""}


@transaction.atomic
def reset_cascade(*, ps_id: str, merchant_username: str = "") -> dict:
    from payments.models import RoutingCascade

    ps = _payment_system(ps_id)
    if ps is None:
        raise ValidationError({"payment_system": "Платёжная система не найдена"})
    merchant_username = (merchant_username or "").strip()
    if not merchant_username:
        RoutingCascade.objects.filter(payment_system=ps, merchant__isnull=True).delete()
        return {"ok": True, "payment_system": ps.name, "merchant": ""}
    merchant = _merchant(merchant_username)
    if merchant is None:
        raise ValidationError({"merchant": "Мерчант не найден"})
    RoutingCascade.objects.filter(payment_system=ps, merchant=merchant).delete()
    return {"ok": True, "payment_system": ps.name, "merchant": merchant.user.username}
