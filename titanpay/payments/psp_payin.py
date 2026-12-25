"""Общие хелперы PSP (FairPay, ExpayOne, Protocol) для pay-in."""
from __future__ import annotations

import logging
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
import random

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

logger = logging.getLogger(__name__)

# Retired PSP traders: never route, never treat as virtual providers.
DISABLED_PSP_TRADER_USERNAMES = frozenset({"botonpay1", "paymap_kzt"})


def decline_payin(pay_in: Any, *, send_callback: bool = True) -> None:
    """Declined без callback при create-fail; совместимо со старым PayIn.declined() без kwargs."""
    try:
        pay_in.declined(send_callback=send_callback)
    except TypeError:
        if send_callback:
            pay_in.declined()
        else:
            from payments.models import PayInStatus

            pay_in.status = PayInStatus.objects.get(name="Declined")
            pay_in.updated_at = timezone.now()
            pay_in.save(update_fields=["status", "updated_at"])


def trader_covers_inflow(trader, usd_amount) -> bool:
    """Regular trader: available >= usd. PSP: available + credit_limit >= usd."""
    if trader is None:
        return False
    usd = Decimal(str(usd_amount or 0))
    bal = Decimal(str(getattr(getattr(trader, "balance_usdt", None), "amount", 0) or 0))
    if is_psp_trader(trader):
        limit = Decimal(str(getattr(trader, "credit_limit", 0) or 0))
        return bal + limit >= usd
    return bal >= usd


def is_psp_trader(trader) -> bool:
    """Виртуальные PSP-трейдеры не используют SMS/liveness — не блокировать по auto_live."""
    if trader is None:
        return False
    from payments import fairpay_client as fc
    from payments import expayone_client as ec
    from payments import protocol_client as pc
    from payments import playments_client as plc
    from payments import astrum_client as asc
    from payments import concored_client as cc
    from payments import bitzone_client as bzc
    from payments import plutus_client as plc2
    from payments import syndicate_client as syc
    from payments import gipay_client as gpc
    from payments import visionx_client as vxc
    from payments import payplat_client as ppc
    from payments import layerone_client as loc
    from payments import patriotpay_client as ppc2
    from payments import prochub_client as prhc
    from payments import nexus_client as nxc
    from payments import prisma_client as pric
    from payments import grx_client as grxc
    from payments import pipay_client as pipc
    from payments import fynzah_client as fzc
    from payments import triada_client as trc

    return (
        fc.is_fairpay_trader(trader)
        or ec.is_expayone_trader(trader)
        or pc.is_protocol_trader(trader)
        or plc.is_playments_trader(trader)
        or asc.is_astrum_trader(trader)
        or cc.is_concored_trader(trader)
        or bzc.is_bitzone_trader(trader)
        or plc2.is_plutus_trader(trader)
        or syc.is_syndicate_trader(trader)
        or gpc.is_gipay_trader(trader)
        or vxc.is_visionx_trader(trader)
        or ppc.is_payplat_trader(trader)
        or loc.is_layerone_trader(trader)
        or ppc2.is_patriotpay_trader(trader)
        or prhc.is_prochub_trader(trader)
        or nxc.is_nexus_trader(trader)
        or pric.is_prisma_trader(trader)
        or grxc.is_grx_trader(trader)
        or pipc.is_pipay_trader(trader)
        or fzc.is_fynzah_trader(trader)
        or trc.is_triada_trader(trader)
    )


def psp_order_usd_ledger_amount(order) -> Decimal:
    """
    USDT для Freeze/Charge у PSP: Transaction.value хранит 2 знака после запятой.
    Микросуммы (< 0.01 USDT) иначе округляются до 0 и complete падает на проверке frozen.
    Для KZT dual FX берём psp_usd_amount (курс провайдера), не merchant usd.
    """
    from payments.dual_fx import order_psp_usd

    raw = order_psp_usd(order)
    if raw <= 0:
        return Decimal("0")
    q = raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if q <= 0:
        q = Decimal("0.01")
    return q


def ensure_psp_frozen_for_complete(order) -> None:
    """
    PSP pay-in: на frozen должна быть сумма заказа в ledger-формате (2 dp).
    После expire/cancel webhook разморозка снимает freeze; перед complete дозамораживаем из available.
    """
    if not getattr(order, "payment_details_id", None):
        return
    trader = order.payment_details.group.trader
    if not is_psp_trader(trader):
        return

    from basics.models import Balance
    from merchant.kzt_settlement import psp_available_allows_debit
    from trade.models import InOrder as InOrderModel
    from trade.models import Transaction, TransactionType

    frozen_bal = Balance.objects.select_for_update().get(pk=trader.frozen_balance_usdt_id)
    need = psp_order_usd_ledger_amount(order)
    if need <= 0:
        return
    if frozen_bal.amount >= need:
        return

    shortfall = (need - frozen_bal.amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if shortfall <= 0:
        return

    available_bal = Balance.objects.select_for_update().get(pk=trader.balance_usdt_id)

    if not psp_available_allows_debit(available_bal, shortfall):
        raise ValidationError(
            {
                "details": (
                    f"PSP trader {trader.user.username}: frozen balance insufficient for complete "
                    f"(order={need}, frozen={frozen_bal.amount}, available={available_bal.amount}, "
                    f"credit={trader.credit_limit})"
                )
            }
        )

    transaction_type = TransactionType.objects.get(name="Freeze")
    Transaction.create(
        _from=trader.balance_usdt,
        _to=trader.frozen_balance_usdt,
        value=shortfall,
        _transaction_type=transaction_type,
        _linked_in_order=order if isinstance(order, InOrderModel) else None,
        _comment="PSP replenish frozen before complete",
    )


_INORDER_OPEN_STATUSES = frozenset({"New", "Money sent by user"})
_INORDER_RELEASE_FREEZE_STATUSES = frozenset(
    {
        "Expired",
        "Cannot process",
        "Cancelled",
        "Cancelled by support",
        "Cancelled by trader",
        "Cancelled by user",
    }
)


def freeze_tx_is_reversed(freeze_tx) -> bool:
    from trade.models import Transaction

    return Transaction.objects.filter(
        linked_in_order_id=freeze_tx.linked_in_order_id,
        transaction_type__name="Deposit",
        from_balance_id=freeze_tx.to_balance_id,
        to_balance_id=freeze_tx.from_balance_id,
        creation_date__gte=freeze_tx.creation_date,
    ).exists()


def inorder_ids_with_unreversed_freezes() -> set:
    from trade.models import Transaction

    order_ids: set = set()
    for fz in Transaction.objects.filter(
        transaction_type__name="Freeze",
        linked_in_order_id__isnull=False,
    ).only("id", "linked_in_order_id", "to_balance_id", "from_balance_id", "creation_date"):
        if not freeze_tx_is_reversed(fz):
            order_ids.add(fz.linked_in_order_id)
    return order_ids


def expected_psp_frozen_usdt(trader) -> Decimal:
    """Сумма freeze по активным InOrder New (ожидаемый frozen у PSP-трейдера)."""
    from trade.models import InOrder

    if not is_psp_trader(trader):
        return Decimal("0")
    total = Decimal("0")
    qs = InOrder.objects.filter(
        payment_details__group__trader=trader,
        status__name__in=_INORDER_OPEN_STATUSES,
    ).only("id", "usd_amount")
    for order in qs:
        total += psp_order_usd_ledger_amount(order)
    return total


def reconcile_stuck_psp_inorder_freezes(*, limit: int = 200) -> int:
    """
    Разморозить InOrder в терминальных статусах, где остались неоткатанные Freeze.
    Вызывается из cron (trade.tasks.update_all).
    """
    from trade.models import InOrder

    order_ids = inorder_ids_with_unreversed_freezes()
    if not order_ids:
        return 0

    fixed = 0
    for order in (
        InOrder.objects.filter(id__in=order_ids)
        .select_related("status", "payment_details__group__trader")
        .order_by("-updated_date")[:limit]
    ):
        status_name = order.status.name if order.status else ""
        if status_name in _INORDER_OPEN_STATUSES:
            continue
        if status_name not in _INORDER_RELEASE_FREEZE_STATUSES and status_name != "Completed":
            continue
        trader = None
        if order.payment_details_id:
            trader = order.payment_details.group.trader
        if trader is None:
            from basics.models import Trader
            from trade.models import Transaction

            fz = (
                Transaction.objects.filter(linked_in_order=order, transaction_type__name="Freeze")
                .order_by("creation_date")
                .first()
            )
            if fz is not None:
                trader = Trader.objects.filter(frozen_balance_usdt_id=fz.to_balance_id).first()
        if trader is None or not is_psp_trader(trader):
            continue
        with transaction.atomic():
            locked = InOrder.objects.select_for_update().get(pk=order.pk)
            locked.unfreeze("PSP reconcile stuck freeze")
        fixed += 1
    return fixed


def psp_trader_frozen_snapshot(trader) -> dict:
    from basics.models import Balance

    frozen = Balance.objects.get(pk=trader.frozen_balance_usdt_id).amount
    available = Balance.objects.get(pk=trader.balance_usdt_id).amount
    expected = expected_psp_frozen_usdt(trader)
    return {
        "trader": trader.user.username,
        "frozen_usdt": frozen,
        "available_usdt": available,
        "expected_frozen_usdt": expected,
        "stuck_usdt": frozen - expected,
    }


def _team_mdr_in_map(groups) -> dict[tuple[int, int], Decimal]:
    """(team_id, payment_system_id) -> mdr_in (для учёта комиссии; не менять ради каскада)."""
    from basics.models import TraderTeamRates

    team_ids = {g.trader.team_id for g in groups if g.trader and g.trader.team_id}
    ps_ids = {g.payment_system_id for g in groups if g.payment_system_id}
    if not team_ids or not ps_ids:
        return {}
    return {
        (row["team_id"], row["payment_system_id"]): row["mdr_in"]
        for row in TraderTeamRates.objects.filter(
            team_id__in=team_ids,
            payment_system_id__in=ps_ids,
        ).values("team_id", "payment_system_id", "mdr_in")
    }


def _parse_priority_map(raw) -> dict[str, int]:
    if isinstance(raw, dict):
        data = raw
    else:
        import json

        try:
            data = json.loads(str(raw or "{}"))
        except (TypeError, ValueError, json.JSONDecodeError):
            data = {}
    out: dict[str, int] = {}
    for key, val in (data or {}).items():
        name = str(key).strip()
        if not name:
            continue
        name = _SHARE_USERNAME_ALIASES.get(name.lower(), name)
        try:
            out[name] = int(val)
        except (TypeError, ValueError):
            continue
    return out


def _psp_routing_priority_map() -> dict[str, int]:
    """username PSP-трейдера → приоритет каскада (меньше = раньше). Не трогает mdr_in."""
    from django.conf import settings

    out = _parse_priority_map(getattr(settings, "PSP_ROUTING_PRIORITY_MAP", None))
    from payments.bitzone_client import bitzone_trader_username
    from payments.gipay_client import gipay_trader_username
    from payments.payplat_client import payplat_trader_username

    # Даже если .env пустой/битый — payplat, gipay и bitzone остаются в начале каскада.
    out.setdefault(payplat_trader_username(), 1)
    out.setdefault(gipay_trader_username(), 2)
    out.setdefault(bitzone_trader_username(), 3)
    out.setdefault("bitzone1", 3)
    from payments.prochub_client import prochub_trader_username

    out.setdefault(prochub_trader_username(), 4)
    out.setdefault("prochub1", 4)
    from payments.nexus_client import nexus_trader_username
    from payments.prisma_client import prisma_trader_username

    out.setdefault(nexus_trader_username(), 8)
    out.setdefault("nexus1", 8)
    # Melbet local KGS: Prisma ahead of PayPlat (payplat default=1).
    out.setdefault(prisma_trader_username(), 0)
    out.setdefault("prisma1", 0)
    from payments.patriotpay_client import patriotpay_kgs_trader_username

    # Local KGS: после Prisma и PayPlat. GiPay в этот каскад не входит.
    out.setdefault(patriotpay_kgs_trader_username(), 5)
    return out


def _merchant_routing_username(merchant) -> str:
    if merchant is None:
        return ""
    if isinstance(merchant, str):
        return merchant.strip().lower()
    user = getattr(merchant, "user", None)
    return (getattr(user, "username", None) or "").strip().lower()


def _psp_routing_priority_by_merchant_maps() -> dict[str, dict[str, int]]:
    """merchant_username(lower) → {psp_username: priority}."""
    from django.conf import settings

    raw = getattr(settings, "PSP_ROUTING_PRIORITY_BY_MERCHANT", None)
    if isinstance(raw, dict):
        data = raw
    else:
        import json

        try:
            data = json.loads(str(raw or "{}"))
        except (TypeError, ValueError, json.JSONDecodeError):
            data = {}
    out: dict[str, dict[str, int]] = {}
    for merchant_key, mapping in (data or {}).items():
        mname = str(merchant_key).strip().lower()
        if not mname or not isinstance(mapping, dict):
            continue
        parsed = _parse_priority_map(mapping)
        if parsed:
            out[mname] = parsed
    return out


# aggrepay: Asterisk (astrum_kzt) первым. Явный ключ aggrepay в env не перетираем.
_AGGREPAY_USERNAME = "aggrepay"
_AGGREPAY_ASTERISK_CASCADE = {"astrum_kzt": 1}


def _aggrepay_asterisk_first() -> bool:
    from django.conf import settings

    raw = getattr(settings, "AGGREPAY_ASTERISK_FIRST", "1")
    return str(raw).strip().lower() not in {"0", "false", "no", "off"}


def _flag_on(raw, default="1") -> bool:
    return str(raw if raw not in (None, "") else default).strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def _is_c2ckzt_payment_system(payment_system) -> bool:
    from django.conf import settings

    if payment_system is None:
        return False
    name = (getattr(payment_system, "name", None) or "").strip().upper()
    expected = (getattr(settings, "C2CKZT_NAME", None) or "C2CKZT").strip().upper()
    return bool(name) and name == expected


def pipaym_c2ckzt_asterisk_usernames() -> frozenset[str]:
    from django.conf import settings

    raw = getattr(settings, "PIPAYM_C2CKZT_ASTERISK_MERCHANTS", "pipaym") or "pipaym"
    return frozenset(p.strip().lower() for p in str(raw).split(",") if p.strip())


def pipaym_c2ckzt_asterisk_only(merchant, payment_system=None) -> bool:
    """pipaym + C2CKZT: только Asterisk, без живых трейдеров и без чужого каскада."""
    from django.conf import settings

    if not _flag_on(getattr(settings, "PIPAYM_C2CKZT_ASTERISK_ONLY", "1")):
        return False
    key = _merchant_routing_username(merchant)
    if not key or key not in pipaym_c2ckzt_asterisk_usernames():
        return False
    return _is_c2ckzt_payment_system(payment_system)


def pipaym_c2ckzt_asterisk_cascade() -> dict[str, int]:
    from payments.astrum_client import astrum_trader_username

    return {(astrum_trader_username() or "astrum_kzt").strip() or "astrum_kzt": 1}


def merchant_psp_priority_map(merchant, payment_system=None) -> dict[str, int] | None:
    """Кастомный каскад мерчанта или None (глобальный).

    Local KZT (C2C/PHONEKZT): второй Astrum и Prochub.
    pipaym C2CKZT: только Asterisk (astrum_kzt).
    Остальные мерчанты и все прочие методы остаются на своём каскаде.
    """
    from payments.payin_remap import local_kzt_cascade_for

    if pipaym_c2ckzt_asterisk_only(merchant, payment_system):
        return pipaym_c2ckzt_asterisk_cascade()
    local_c2c = local_kzt_cascade_for(merchant, payment_system)
    if local_c2c is not None:
        return local_c2c
    key = _merchant_routing_username(merchant)
    if not key:
        return None
    maps = _psp_routing_priority_by_merchant_maps()
    if key == _AGGREPAY_USERNAME and key not in maps and _aggrepay_asterisk_first():
        return dict(_AGGREPAY_ASTERISK_CASCADE)
    from payments.astrum_client import astrum_local_merchant_usernames, astrum_local_trader_username

    if key in astrum_local_merchant_usernames() and key not in maps:
        return {astrum_local_trader_username(): 1}
    return maps.get(key)


def _psp_first_merchant_usernames() -> frozenset[str]:
    from django.conf import settings

    raw = getattr(settings, "PSP_ROUTING_PSP_FIRST_MERCHANTS", "") or ""
    return frozenset(p.strip().lower() for p in str(raw).split(",") if p.strip())


def merchant_wants_psp_first(merchant, payment_system=None) -> bool:
    """PSP раньше живых трейдеров (mostbet: patriot → traders, aggrepay: astrum → traders)."""
    from payments.payin_remap import local_kzt_cascade_for

    if pipaym_c2ckzt_asterisk_only(merchant, payment_system):
        return True
    if local_kzt_cascade_for(merchant, payment_system) is not None:
        return True
    key = _merchant_routing_username(merchant)
    if not key:
        return False
    if key == _AGGREPAY_USERNAME and _aggrepay_asterisk_first():
        return True
    from payments.astrum_client import astrum_local_merchant_usernames

    if key in astrum_local_merchant_usernames():
        return True
    return key in _psp_first_merchant_usernames()


def psp_routing_priority_for_trader(trader, merchant=None, payment_system=None) -> int:
    """Приоритет в PSP-каскаде (1 = первый). По умолчанию 100."""
    if trader is None or not getattr(trader, "user", None):
        return 100
    username = (trader.user.username or "").strip()
    if not username:
        return 100
    custom = merchant_psp_priority_map(merchant, payment_system=payment_system)
    mapping = custom if custom is not None else _psp_routing_priority_map()
    if username in mapping:
        return mapping[username]
    lower = {str(k).lower(): v for k, v in mapping.items()}
    return lower.get(username.lower(), 100)


def _trader_username(trader) -> str:
    if trader is None or not getattr(trader, "user", None):
        return ""
    return (trader.user.username or "").strip()


def _group_username(group) -> str:
    return _trader_username(getattr(group, "trader", None))


# Короткое имя из .env → username трейдера. Иначе "gipay" не матчится с gipay1.
_SHARE_USERNAME_ALIASES = {
    "gipay": "gipay1",
    "payplat": "payplat1",
    "visionx": "visionx1",
    "layerone": "layerone1",
    "patriotpay": "patriot1",
    "patriot": "patriot1",
    "bitzone": "bitzone1",
    "plutus": "plutus1",
    "astrum": "astrum_kzt",
    "asterisk": "astrum_kzt",
    "asterisk_local": "astrum_local_kzt",
    "astrum_local": "astrum_local_kzt",
    "protocol": "protocol1",
    "prochub": "prochub1",
    "nexus": "nexus1",
}


def parse_routing_share_map(raw=None) -> dict[str, Decimal]:
    """username (lower) → вес доли. 0 и отрицательные отбрасываются."""
    from django.conf import settings

    if raw is None:
        raw = getattr(settings, "PSP_ROUTING_SHARE_MAP", None)
    if isinstance(raw, dict):
        data = raw
    else:
        import json

        try:
            data = json.loads(str(raw or "{}"))
        except (TypeError, ValueError, json.JSONDecodeError):
            data = {}
    out: dict[str, Decimal] = {}
    for key, val in (data or {}).items():
        name = str(key).strip().lower()
        if not name:
            continue
        name = _SHARE_USERNAME_ALIASES.get(name, name)
        try:
            weight = Decimal(str(val))
        except (InvalidOperation, TypeError, ValueError):
            continue
        if weight > 0:
            out[name] = weight
    return out


def get_routing_share_map() -> dict[str, Decimal]:
    return parse_routing_share_map()


def psp_routing_share_enabled() -> bool:
    return bool(get_routing_share_map())


def get_share_window_hours() -> int:
    from django.conf import settings

    raw = getattr(settings, "PSP_ROUTING_SHARE_WINDOW_HOURS", 24)
    try:
        hours = int(raw)
    except (TypeError, ValueError):
        hours = 24
    return max(1, min(hours, 24 * 14))


def fetch_psp_share_volumes(
    usernames,
    *,
    payment_system_ids=None,
    window_hours: int | None = None,
) -> dict[str, Decimal]:
    """
    Сумма PayIn.amount, назначенная каждому PSP за скользящее окно.

    Declined не считаем (заявка не ушла провайдеру / create fail).
    Не lifetime current_volume: иначе PSP с маленькой историей заберёт весь поток.
    """
    from datetime import timedelta

    from django.db.models import Sum

    from payments.models import PayIn

    names = [str(u).strip() for u in usernames if str(u or "").strip()]
    if not names:
        return {}
    hours = window_hours if window_hours is not None else get_share_window_hours()
    since = timezone.now() - timedelta(hours=hours)
    qs = PayIn.objects.filter(
        created_at__gte=since,
        order__payment_details__group__trader__user__username__in=names,
    ).exclude(status__name="Declined")
    if payment_system_ids:
        qs = qs.filter(payment_system_id__in=list(payment_system_ids))
    rows = qs.values("order__payment_details__group__trader__user__username").annotate(
        total=Sum("amount")
    )
    out = {n.lower(): Decimal("0") for n in names}
    for row in rows:
        uname = (
            row.get("order__payment_details__group__trader__user__username") or ""
        ).strip().lower()
        if uname in out:
            out[uname] = row["total"] or Decimal("0")
    return out


def share_metrics_for_groups(groups, *, share_volumes=None) -> dict[str, dict]:
    """
    Метрики доли среди PSP, которые есть в текущей выборке и имеют вес > 0.

    target/actual — доли 0..1 от суммы весов/объёма присутствующих.
    deficit = target - actual. Только для diagnose/trace; роутинг выбирает
    взвешенно-случайно, без догона этого дефицита.
    """
    shares = get_routing_share_map()
    if not shares:
        return {}
    seen: list[str] = []
    for group in groups:
        uname = _group_username(group).lower()
        if uname and shares.get(uname, Decimal("0")) > 0 and uname not in seen:
            seen.append(uname)
    if not seen:
        return {}
    total_weight = sum(shares[u] for u in seen)
    if total_weight <= 0:
        return {}
    if share_volumes is None:
        ps_ids = {getattr(group, "payment_system_id", None) for group in groups}
        ps_ids.discard(None)
        volumes = fetch_psp_share_volumes(seen, payment_system_ids=ps_ids)
    else:
        volumes = {
            str(key).strip().lower(): Decimal(str(val or 0))
            for key, val in share_volumes.items()
        }
    window_total = sum(volumes.get(u, Decimal("0")) for u in seen)
    metrics: dict[str, dict] = {}
    for uname in seen:
        weight = shares[uname]
        target = weight / total_weight
        volume = volumes.get(uname, Decimal("0"))
        actual = (volume / window_total) if window_total > 0 else Decimal("0")
        metrics[uname] = {
            "weight": weight,
            "target": target,
            "actual": actual,
            "deficit": target - actual,
            "volume": volume,
            "window_total": window_total,
        }
    return metrics


def _weight_for_group(group, shares: dict[str, Decimal]) -> Decimal:
    return shares.get(_group_username(group).lower(), Decimal("0"))


def _weighted_shuffle(groups, shares: dict[str, Decimal], *, rng=None):
    """
    Выбор без возвращения: вероятность первого слота = доля из SHARE_MAP.

    Не догоняем историю за 24ч — иначе payplat с большим окном отдаёт 100% gipay,
    пока тот не наберёт целевой %. Нужен % от текущего потока заявок.
    """
    remaining = list(groups)
    ordered = []
    rng = rng or random
    while remaining:
        total = sum(_weight_for_group(g, shares) for g in remaining)
        if total <= 0:
            ordered.extend(remaining)
            break
        draw = Decimal(str(rng.random())) * total
        acc = Decimal("0")
        idx = len(remaining) - 1
        for i, group in enumerate(remaining):
            acc += _weight_for_group(group, shares)
            if draw <= acc:
                idx = i
                break
        ordered.append(remaining.pop(idx))
    return ordered


def sort_groups_for_routing(
    groups, amount=None, *, share_volumes=None, rng=None, merchant=None, payment_system=None
):
    """
    Порядок выбора группы.

    По умолчанию: живые трейдеры первыми (равномерно по выдачам/open за окно),
    затем PSP. HUMAN_ROUTING_FAIR=0 — снова только current_volume.
    Если мерчант в PSP_ROUTING_PSP_FIRST_MERCHANTS (mostbet) или это aggrepay:
    PSP первыми, живые после — и после отказа API уйдут через human fallback.
    aggrepay без своего ключа в map: только astrum_kzt, затем команды трейдеров.

    Если задан PSP_ROUTING_SHARE_MAP — среди провайдеров с долей > 0
    порядок взвешенно-случайный. SHARE_MAP не применяется при per-merchant каскаде.

    Если у мерчанта есть PSP_ROUTING_PRIORITY_BY_MERCHANT — только его каскад
    среди PSP. При psp_first в каскад PSP попадают только username из map
    (mostbet:{"patriot1":1} → только Patriot, потом трейдеры).

    share_volumes оставлен для совместимости (диагностика), на порядок не влияет.
    rng — random.Random для тестов.
    """
    groups = without_gipay_on_local_kgs(groups, payment_system)
    if not groups:
        return groups
    pipaym_asterisk = pipaym_c2ckzt_asterisk_only(merchant, payment_system)
    saved = None
    if not pipaym_asterisk:
        try:
            from payments.cascade_board import apply_saved_cascade

            saved = apply_saved_cascade(groups, merchant, payment_system)
        except Exception:
            logger.exception("saved cascade lookup failed")
            saved = None
    if saved is not None:
        from payments.cascade_board import keep_c2ckzt_astrum

        saved = keep_c2ckzt_astrum(saved, groups, payment_system)
        return without_gipay_on_local_kgs(saved, payment_system)
    psp = [g for g in groups if is_psp_trader(g.trader) or is_preferred_payin_psp(g.trader)]
    rest = [g for g in groups if g not in psp]
    mdr_map = _team_mdr_in_map(psp) if psp else {}
    custom_map = merchant_psp_priority_map(merchant, payment_system=payment_system)
    psp_first = merchant_wants_psp_first(merchant, payment_system=payment_system)
    from payments.payin_remap import local_kzt_cascade_for

    if local_kzt_cascade_for(merchant, payment_system) is not None or pipaym_asterisk:
        rest = []

    # mostbet psp_first + map: не тащим gipay/payplat перед живыми трейдерами.
    if psp_first and custom_map:
        allowed = {str(k).strip().lower() for k in custom_map}
        psp = [g for g in psp if _group_username(g).lower() in allowed]

    # Живые: равномерно по числу выдач/открытых (не current_volume — он падает на Expired
    # и отдаёт весь поток «проигрывающему» трейдеру). См. trade.routing.human_fair.
    try:
        from trade.routing.human_fair import fair_routing_enabled, sort_human_groups

        if fair_routing_enabled():
            rest_sorted = sort_human_groups(rest)
        else:
            rest_sorted = sorted(
                rest,
                key=lambda g: (
                    g.current_volume or Decimal(0),
                    _group_username(g),
                ),
            )
    except Exception:
        logger.exception("human fair sort failed; fallback volume ASC")
        rest_sorted = sorted(
            rest,
            key=lambda g: (
                g.current_volume or Decimal(0),
                _group_username(g),
            ),
        )

    def cascade_key(group):
        trader = group.trader
        team_id = getattr(trader, "team_id", None) if trader else None
        return (
            psp_routing_priority_for_trader(
                trader, merchant=merchant, payment_system=payment_system
            ),
            mdr_map.get((team_id, group.payment_system_id), Decimal("999")),
            group.current_volume or Decimal(0),
            _group_username(group),
        )

    # Per-merchant каскад: строго по priority среди PSP, без глобальных долей.
    if custom_map is not None:
        psp_sorted = sorted(psp, key=cascade_key)
        try:
            logger.info(
                "PSP_MERCHANT_CASCADE merchant=%s psp_first=%s humans=%s psp=%s",
                _merchant_routing_username(merchant),
                int(psp_first),
                [_group_username(g) for g in rest_sorted[:8]],
                [_group_username(g) for g in psp_sorted[:8]],
            )
        except Exception:
            pass
        from payments.cascade_board import keep_c2ckzt_astrum

        ordered = psp_sorted + rest_sorted if psp_first else rest_sorted + psp_sorted
        return keep_c2ckzt_astrum(ordered, groups, payment_system)

    shares = get_routing_share_map()
    weighted = [
        g for g in psp if shares.get(_group_username(g).lower(), Decimal("0")) > 0
    ]
    if shares and weighted:
        unweighted = [
            g for g in psp if shares.get(_group_username(g).lower(), Decimal("0")) <= 0
        ]
        picked = _weighted_shuffle(weighted, shares, rng=rng)
        try:
            names = [_group_username(g) for g in picked]
            logger.info(
                "PSP_SHARE_PICK order=%s weights=%s",
                names,
                {k: str(v) for k, v in shares.items() if k in {n.lower() for n in names}},
            )
        except Exception:
            pass
        psp_sorted = picked + sorted(unweighted, key=cascade_key)
    else:
        psp_sorted = sorted(psp, key=cascade_key)
    ordered = psp_sorted + rest_sorted if psp_first else rest_sorted + psp_sorted
    if is_local_kgs_payment_system(payment_system):
        # Фиксированный порядок Киргизии, доли KZT-каскада его не двигают.
        return apply_preferred_psp_order(
            ordered, merchant=merchant, payment_system=payment_system
        )
    from payments.cascade_board import keep_c2ckzt_astrum

    return keep_c2ckzt_astrum(ordered, groups, payment_system)


def psp_routing_amount_ok(trader, amount) -> bool:
    """Сумма не ограничивает выбор PSP — лимиты только MerchantSolution и ответ API провайдера."""
    return True


def is_local_kgs_payment_system(payment_system) -> bool:
    """Локальные методы Киргизии: C2CKGS, PHONEKGS, QRKGS."""
    if payment_system is None:
        return False
    if isinstance(payment_system, str):
        name = payment_system
    else:
        name = getattr(payment_system, "name", None) or ""
    name = str(name).strip()
    if not name:
        return False
    from trade.routing.ps_names import melbet_kgs_ps_names

    return name.upper() in {item.upper() for item in melbet_kgs_ps_names()}


def gipay_usernames_blocked_on_local_kgs() -> tuple[str, ...]:
    from payments.gipay_client import gipay_trader_username

    names: list[str] = []
    for raw in (gipay_trader_username(), "gipay1"):
        name = (raw or "").strip()
        if name and name not in names:
            names.append(name)
    return tuple(names)


def _group_is_gipay(group) -> bool:
    trader = getattr(group, "trader", None)
    user = getattr(trader, "user", None) if trader is not None else None
    username = (getattr(user, "username", None) or "").strip().lower()
    if not username:
        return False
    blocked = {name.lower() for name in gipay_usernames_blocked_on_local_kgs()}
    return username in blocked or username == "gipay"


def without_gipay_on_local_kgs(groups, payment_system):
    """GiPay не участвует в локальном каскаде KGS."""
    groups = list(groups)
    if not is_local_kgs_payment_system(payment_system):
        return groups
    return [group for group in groups if not _group_is_gipay(group)]


def preferred_payin_psp_usernames() -> tuple[str, ...]:
    """prisma (KGS) / payplat / gipay всегда в каскаде, даже если .env переименовал username.

    На локальных C2CKGS / PHONEKGS / QRKGS GiPay из каскада выкидывается отдельно.
    """
    from payments.gipay_client import gipay_trader_username
    from payments.payplat_client import payplat_trader_username
    from payments.patriotpay_client import patriotpay_kgs_trader_username
    from payments.prisma_client import prisma_trader_username

    names: list[str] = []
    # Prisma ahead of PayPlat for Melbet local KGS (card/phone/qr).
    for raw in (
        prisma_trader_username(),
        "prisma1",
        payplat_trader_username(),
        "payplat1",
        gipay_trader_username(),
        "gipay1",
        patriotpay_kgs_trader_username(),
    ):
        name = (raw or "").strip()
        if name and name not in names:
            names.append(name)
    return tuple(names)


def is_preferred_payin_psp(trader) -> bool:
    if trader is None or not getattr(trader, "user", None):
        return False
    actual = (trader.user.username or "").strip().lower()
    if not actual:
        return False
    return actual in {n.lower() for n in preferred_payin_psp_usernames()}


def apply_preferred_psp_order(groups, merchant=None, payment_system=None):
    """
    Среди PSP: prisma → payplat → gipay раньше остальных preferred.
    На локальном KGS GiPay в этот список не попадает.
    Живых трейдеров не двигаем — они остаются впереди каскада.

    Если включён PSP_ROUTING_SHARE_MAP — не переставляем: иначе доли
    из sort_groups_for_routing сбросятся в payplat-first.
    Per-merchant каскад тоже не трогаем.
    """
    groups = without_gipay_on_local_kgs(groups, payment_system)
    if not groups:
        return groups
    # На локальном KGS порядок всегда prisma → payplat → patriot, даже если включены доли.
    if psp_routing_share_enabled() and not is_local_kgs_payment_system(payment_system):
        return groups
    try:
        from payments.cascade_board import saved_cascade_active

        if saved_cascade_active(merchant, payment_system):
            return groups
    except Exception:
        logger.exception("saved cascade check failed")
    if merchant_psp_priority_map(merchant, payment_system=payment_system) is not None:
        return groups
    humans = [
        g for g in groups
        if not (is_psp_trader(g.trader) or is_preferred_payin_psp(g.trader))
    ]
    psp = [g for g in groups if g not in humans]
    pref_order = {n.lower(): i for i, n in enumerate(preferred_payin_psp_usernames())}
    preferred = []
    other = []
    for group in psp:
        uname = _group_username(group).lower()
        if uname in pref_order:
            preferred.append(group)
        else:
            other.append(group)
    preferred.sort(key=lambda g: pref_order.get(_group_username(g).lower(), 99))
    return humans + preferred + other


def psp_trader_usernames() -> frozenset[str]:
    """Usernames виртуальных PSP-трейдеров (для роутинга)."""
    from django.conf import settings
    from payments import fairpay_client as fc
    from payments import expayone_client as ec
    from payments import protocol_client as pc
    from payments import playments_client as plc
    from payments import astrum_client as asc
    from payments import concored_client as cc
    from payments import bitzone_client as bzc
    from payments import plutus_client as pltc
    from payments import syndicate_client as syc
    from payments import gipay_client as gpc
    from payments import visionx_client as vxc
    from payments import payplat_client as ppc
    from payments import layerone_client as loc
    from payments import patriotpay_client as ppc2
    from payments import prochub_client as prhc
    from payments import nexus_client as nxc
    from payments import prisma_client as pric
    from payments import pipay_client as pipc
    from payments import fynzah_client as fzc
    from payments import triada_client as trc

    names = {
        fc.fairpay_trader_username(),
        ec.expayone_trader_username(),
        pc.protocol_trader_username(),
        plc.playments_trader_username(),
        asc.astrum_trader_username(),
        asc.astrum_local_trader_username(),
        cc.concored_trader_username(),
        bzc.bitzone_trader_username(),
        pltc.plutus_trader_username(),
        syc.syndicate_trader_username(),
        gpc.gipay_trader_username(),
        vxc.visionx_trader_username(),
        ppc.payplat_trader_username(),
        loc.layerone_trader_username(),
        ppc2.patriotpay_trader_username(),
        ppc2.patriotpay_local_trader_username(),
        ppc2.patriotpay_kgs_trader_username(),
        prhc.prochub_trader_username(),
        prhc.prochub_local_trader_username(),
        nxc.nexus_trader_username(),
        nxc.nexus_local_trader_username(),
        pric.prisma_trader_username(),
        pipc.pipay_trader_username(),
        fzc.fynzah_trader_username(),
        trc.triada_trader_username(),
        "payplat1",
        "gipay1",
        "layerone1",
        "plutus1",
        "patriot1",
        "prochub1",
        "nexus1",
        "prisma1",
    }
    extra = getattr(settings, "PSP_TRADER_USERNAMES", None)
    if isinstance(extra, str) and extra.strip():
        names.update(u.strip() for u in extra.split(",") if u.strip())
    elif isinstance(extra, (list, tuple, set)):
        names.update(str(u).strip() for u in extra if str(u).strip())
    disabled = {n.lower() for n in DISABLED_PSP_TRADER_USERNAMES}
    return frozenset(n for n in names if n and n.lower() not in disabled)


def filter_inorders_for_trader_lk(qs):
    """Трейдеру — только живые заявки с реальными реквизитами; без PSP/Cannot process/Declined."""
    usernames = psp_trader_usernames()
    if usernames:
        qs = qs.exclude(payment_details__group__trader__user__username__in=usernames)
    return (
        qs.exclude(status__name="Cannot process")
        .exclude(payment_details__isnull=True)
        .exclude(pay_in__status__name="Declined")
    )


def requisite_payload_has_fields(req: dict | None) -> bool:
    if not req or not isinstance(req, dict):
        return False
    return bool(
        str(req.get("card_number") or "").strip()
        or str(req.get("phone") or "").strip()
        or str(req.get("deposit_number") or "").strip()
        or str(req.get("deeplink") or "").strip()
        or str(req.get("payment_form_url") or "").strip()
        or str(req.get("qr_image_url") or "").strip()
        or str(req.get("qr_payload") or "").strip()
    )


def requisite_for_payin(pay_in: Any) -> dict | None:
    from payments import fairpay_client as fc
    from payments import expayone_client as ec
    from payments import protocol_client as pc
    from payments import playments_client as plc
    from payments import concored_client as cc
    from payments import bitzone_client as bzc
    from payments import plutus_client as pltc
    from payments import astrum_client as asc
    from payments import syndicate_client as syc
    from payments import gipay_client as gpc
    from payments import visionx_client as vxc
    from payments import payplat_client as ppc
    from payments import layerone_client as loc
    from payments import patriotpay_client as ppc2
    from payments import prochub_client as prhc
    from payments import nexus_client as nxc
    from payments import prisma_client as pric
    from payments import grx_client as grxc
    from payments import pipay_client as pipc
    from payments import fynzah_client as fzc
    from payments import triada_client as trc

    for getter in (
        fc.fairpay_requisite_for_payin,
        ec.expayone_requisite_for_payin,
        pc.protocol_requisite_for_payin,
        plc.playments_requisite_for_payin,
        cc.concored_requisite_for_payin,
        bzc.bitzone_requisite_for_payin,
        pltc.plutus_requisite_for_payin,
        asc.astrum_requisite_for_payin,
        syc.syndicate_requisite_for_payin,
        gpc.gipay_requisite_for_payin,
        vxc.visionx_requisite_for_payin,
        ppc.payplat_requisite_for_payin,
        loc.layerone_requisite_for_payin,
        ppc2.patriotpay_requisite_for_payin,
        prhc.prochub_requisite_for_payin,
        pric.prisma_requisite_for_payin,
        nxc.nexus_requisite_for_payin,
        grxc.grx_requisite_for_payin,
        pipc.pipay_requisite_for_payin,
        fzc.fynzah_requisite_for_payin,
        trc.triada_requisite_for_payin,
    ):
        req = getter(pay_in)
        if requisite_payload_has_fields(req):
            return req
    return None


def enrich_payin_payment_details(representation: dict, pay_in: Any) -> dict:
    from payments import fairpay_client as fc
    from payments import expayone_client as ec
    from payments import protocol_client as pc
    from payments import playments_client as plc
    from payments import concored_client as cc
    from payments import bitzone_client as bzc
    from payments import plutus_client as pltc
    from payments import astrum_client as asc
    from payments import syndicate_client as syc
    from payments import gipay_client as gpc
    from payments import visionx_client as vxc
    from payments import payplat_client as ppc
    from payments import layerone_client as loc
    from payments import patriotpay_client as ppc2
    from payments import prochub_client as prhc
    from payments import nexus_client as nxc
    from payments import prisma_client as pric
    from payments import grx_client as grxc
    from payments import pipay_client as pipc
    from payments import fynzah_client as fzc
    from payments import triada_client as trc

    representation = fc.enrich_payin_payment_details(representation, pay_in)
    representation = ec.enrich_payin_payment_details(representation, pay_in)
    representation = pc.enrich_payin_payment_details(representation, pay_in)
    representation = plc.enrich_payin_payment_details(representation, pay_in)
    representation = cc.enrich_payin_payment_details(representation, pay_in)
    representation = bzc.enrich_payin_payment_details(representation, pay_in)
    representation = pltc.enrich_payin_payment_details(representation, pay_in)
    representation = asc.enrich_payin_payment_details(representation, pay_in)
    representation = syc.enrich_payin_payment_details(representation, pay_in)
    representation = pipc.enrich_payin_payment_details(
        grxc.enrich_payin_payment_details(
        nxc.enrich_payin_payment_details(
        pric.enrich_payin_payment_details(
            prhc.enrich_payin_payment_details(
                ppc2.enrich_payin_payment_details(
                    loc.enrich_payin_payment_details(
                        ppc.enrich_payin_payment_details(
                            vxc.enrich_payin_payment_details(
                                gpc.enrich_payin_payment_details(representation, pay_in),
                                pay_in,
                            ),
                            pay_in,
                        ),
                        pay_in,
                    ),
                    pay_in,
                ),
                pay_in,
            ),
            pay_in,
        ),
        pay_in,
    ),
        pay_in,
    ),
        pay_in,
    )
    representation = fzc.enrich_payin_payment_details(representation, pay_in)
    return trc.enrich_payin_payment_details(representation, pay_in)

def payin_routed_group(pay_in: Any):
    """PaymentDetailsGroup, подобранная роутингом для pay-in."""
    order = getattr(pay_in, "order", None)
    if order is None or order.payment_details is None:
        return None
    return order.payment_details.group


def payin_routed_group_matches_ps(pay_in: Any) -> bool:
    """payment_system заявки совпадает с PS включённой виртуальной группы."""
    group = payin_routed_group(pay_in)
    if group is None or not pay_in.payment_system_id:
        return False
    return group.payment_system_id == pay_in.payment_system_id


def payin_routed_psp_group_active(pay_in: Any) -> bool:
    """Виртуальная группа активна (in_active + status=1)."""
    group = payin_routed_group(pay_in)
    if group is None:
        return False
    return bool(group.in_active and group.status == 1)


def _is_virtual_psp_payment_details(payment_details) -> bool:
    if payment_details is None:
        return False
    owner = (getattr(payment_details.group, "owner", None) or "").lower()
    return "virtual drop" in owner


def payin_requires_psp_api_requisites(pay_in: Any) -> bool:
    """Заявка ушла на виртуальную PSP-группу — реквизиты только из API провайдера."""
    order = getattr(pay_in, "order", None)
    if order is None or order.payment_details is None:
        return False
    trader = order.payment_details.group.trader
    if is_psp_trader(trader):
        return True
    uname = trader.user.username if trader and getattr(trader, "user", None) else ""
    if uname and uname in psp_trader_usernames():
        return True
    return _is_virtual_psp_payment_details(order.payment_details)


def ensure_psp_payin_requisites_or_decline(pay_in: Any, *, provider: str | None = None) -> None:
    """После attach: нет реквизитов PSP → Cannot process + Declined (для ответа мерчанту)."""
    if not payin_requires_psp_api_requisites(pay_in):
        return
    if _payin_has_psp_requisite(pay_in):
        return
    pay_in.refresh_from_db()
    if pay_in.status and pay_in.status.name == "Declined":
        return
    mark_inorder_cannot_process_from_psp_api(pay_in, provider=provider or "missing_requisite")
    pay_in.refresh_from_db()


def _psp_provider_for_trader(trader):
    """Провайдер PSP по трейдеру подобранного реквизита (виртуальная группа)."""
    from payments import expayone_client as ec
    from payments import fairpay_client as fc
    from payments import protocol_client as pc
    from payments import playments_client as plc
    from payments import concored_client as cc
    from payments import bitzone_client as bzc
    from payments import plutus_client as pltc
    from payments import astrum_client as asc
    from payments import syndicate_client as syc
    from payments import gipay_client as gpc
    from payments import visionx_client as vxc
    from payments import payplat_client as ppc
    from payments import layerone_client as loc
    from payments import patriotpay_client as ppc2
    from payments import prochub_client as prhc
    from payments import nexus_client as nxc
    from payments import prisma_client as pric
    from payments import grx_client as grxc
    from payments import pipay_client as pipc
    from payments import fynzah_client as fzc
    from payments import triada_client as trc

    if pc.is_protocol_trader(trader):
        return "protocol", pc.try_attach_protocol_session
    if loc.is_layerone_trader(trader):
        return "layerone", loc.try_attach_layerone_session
    if ppc2.is_patriotpay_trader(trader):
        return "patriotpay", ppc2.try_attach_patriotpay_session
    if prhc.is_prochub_trader(trader):
        return "prochub", prhc.try_attach_prochub_session
    if pric.is_prisma_trader(trader):
        return "prisma", pric.try_attach_prisma_session
    if nxc.is_nexus_trader(trader):
        return "nexus", nxc.try_attach_nexus_session
    if gpc.is_gipay_trader(trader):
        return "gipay", gpc.try_attach_gipay_session
    if vxc.is_visionx_trader(trader):
        return "visionx", vxc.try_attach_visionx_session
    if ppc.is_payplat_trader(trader):
        return "payplat", ppc.try_attach_payplat_session
    if ec.is_expayone_trader(trader):
        return "expayone", ec.try_attach_expayone_session
    if bzc.is_bitzone_trader(trader):
        return "bitzone", bzc.try_attach_bitzone_session
    if pltc.is_plutus_trader(trader):
        return "plutus", pltc.try_attach_plutus_session
    if asc.is_astrum_trader(trader):
        return "astrum", asc.try_attach_astrum_session
    if grxc.is_grx_trader(trader):
        return "grx", grxc.try_attach_grx_session
    if pipc.is_pipay_trader(trader):
        return "pipay", pipc.try_attach_pipay_session
    if fzc.is_fynzah_trader(trader):
        return "fynzah", fzc.try_attach_fynzah_session
    if trc.is_triada_trader(trader):
        return "triada", trc.try_attach_triada_session
    if syc.is_syndicate_trader(trader):
        return "syndicate", syc.try_attach_syndicate_session
    if fc.is_fairpay_trader(trader):
        return "fairpay", fc.try_attach_fairpay_session
    if plc.is_playments_trader(trader):
        return "playments", plc.try_attach_playments_session
    if cc.is_concored_trader(trader):
        return "concored", cc.try_attach_concored_session
    return None, None


def _swap_inorder_payment_details(pay_in: Any, new_detail, amount: Decimal) -> None:
    """Переключить InOrder на другую группу (PSP↔PSP или PSP→живой трейдер).

    Размораживает старого трейдера и фризит нового — иначе hold зависает на Patriot.
    """
    from basics.models import PaymentDetailsGroup, TraderTeamRates
    from django.db.models import F
    from payments.dual_fx import apply_dual_fx_to_order
    from trade.models import InOrder

    order = pay_in.order
    if order is None or new_detail is None:
        return
    old_detail = order.payment_details
    with transaction.atomic():
        od = InOrder.objects.select_for_update().get(pk=order.pk)
        if od.payment_details_id:
            od.unfreeze("Cascade re-route")
        od.payment_details = new_detail
        trader = new_detail.group.trader if new_detail.group_id else None
        quote = apply_dual_fx_to_order(od, trader)
        if trader is not None and od.solution_id:
            team_rate = TraderTeamRates.objects.filter(
                team=trader.team, payment_system=od.solution.payment_system
            ).first()
            if team_rate is not None:
                od.trader_fee = team_rate.mdr_in * quote.psp_usd / Decimal("100")
        od.save(update_fields=["payment_details", "merchant_rate", "psp_rate", "psp_usd_amount", "trader_fee"])
        if od.payment_details_id:
            od.freeze("Cascade re-route")
        if old_detail and old_detail.group_id != new_detail.group_id:
            PaymentDetailsGroup.objects.filter(pk=old_detail.group_id).update(
                current_volume=F("current_volume") - amount,
            )
            PaymentDetailsGroup.objects.filter(pk=new_detail.group_id).update(
                current_volume=F("current_volume") + amount,
            )
    pay_in.refresh_from_db()
    order.refresh_from_db()


def _iter_psp_fallback_candidates(pay_in: Any, *, exclude_trader_id: int | None):
    """Альтернативные PSP-группы на том же PS (кроме уже попробованного трейдера)."""
    from basics.models import PaymentDetails, PaymentDetailsGroup

    order = pay_in.order
    if order is None:
        return
    ps = pay_in.payment_system
    amount = pay_in.amount
    # Не фильтруем по MerchantSolution.traffic: виртуальные группы payplat/gipay
    # часто только Standard, а solution может ссылаться на другой TrafficType.
    groups = list(
        PaymentDetailsGroup.objects.filter(
            payment_system=ps,
            status=1,
            in_active=True,
            work_type="by_card",
            trader__blocked=False,
            trader__user__username__in=psp_trader_usernames(),
        )
        .select_related("trader", "trader__user", "trader__team", "trader__balance_usdt")
    )
    from payments.cascade_board import include_c2ckzt_astrum_groups

    groups = include_c2ckzt_astrum_groups(groups, ps)
    seen_trader_ids: set[int] = set()
    merchant = None
    if order is not None:
        solution = getattr(order, "solution", None)
        merchant = getattr(solution, "merchant", None) if solution is not None else None
    from payments.payin_remap import local_kzt_provider_groups, local_kzt_cascade_for

    if ps is not None and local_kzt_cascade_for(merchant, ps) is not None:
        have = {g.id for g in groups}
        extra = local_kzt_provider_groups(ps).select_related(
            "trader", "trader__user", "trader__team", "trader__balance_usdt"
        )
        for group in extra:
            if group.id not in have:
                groups.append(group)
                have.add(group.id)
    from payments.deal_margin import margin_ok_for_group

    for group in sort_groups_for_routing(
        groups, amount, merchant=merchant, payment_system=ps
    ):
        if exclude_trader_id is not None and group.trader_id == exclude_trader_id:
            continue
        from payments.astrum_client import astrum_trader_allowed_for_merchant

        if not astrum_trader_allowed_for_merchant(group.trader, merchant, payment_system=ps):
            continue
        if group.trader_id in seen_trader_ids:
            continue
        if not is_psp_trader(group.trader) and not is_preferred_payin_psp(group.trader):
            continue
        if ps is not None:
            margin_ok, _skip = margin_ok_for_group(
                group,
                amount=amount,
                payment_system=ps,
                merchant=merchant,
                cross_border_currency=getattr(pay_in, "cross_border_currency", "") or "",
            )
            if not margin_ok:
                continue
        details_base = PaymentDetails.objects.filter(
            group=group,
            status=1,
            sberpay_enabled=False,
            sbp_enabled=False,
        )
        ps_name = (getattr(ps, "name", None) or "").strip().upper()
        if ps_name in {"PHONEKGS", "PHONEKZT"}:
            # Phone PS: stub может быть только с phone (без card) — иначе fallback пустой.
            detail = (
                details_base.exclude(phone__isnull=True)
                .exclude(phone="")
                .first()
            ) or details_base.exclude(card_number__isnull=True).exclude(card_number="").first()
        else:
            detail = details_base.exclude(card_number__isnull=True).exclude(card_number="").first()
        if detail is not None:
            provider_name, attach = _psp_provider_for_trader(group.trader)
            if attach is not None:
                seen_trader_ids.add(group.trader_id)
                yield provider_name, attach, detail


def _attach_until_bank_allowed(pay_in: Any, attach, provider_name: str) -> bool:
    """Для artur_kids грузинский банк не принимаем: отменяем сделку и спрашиваем ещё раз."""
    from payments.georgian_banks import (
        georgian_bank_retry_limit,
        payin_blocks_georgian_banks,
        requisite_bank,
        requisite_bank_is_georgian,
        scrub_psp_sessions,
    )
    from payments.payin_trace import Direction, trace_log

    if not payin_blocks_georgian_banks(pay_in):
        return attach(pay_in) is True

    limit = georgian_bank_retry_limit()
    for attempt in range(1, limit + 1):
        try:
            result = attach(pay_in)
        except Exception:  # noqa: BLE001
            logger.exception(
                "PSP attach raised pay_in_id=%s provider=%s attempt=%s",
                getattr(pay_in, "id", None),
                provider_name,
                attempt,
            )
            return False
        if result is not True:
            return False
        req = requisite_for_payin(pay_in)
        if not requisite_bank_is_georgian(req):
            return True
        bank = requisite_bank(req)
        logger.info(
            "Georgian bank blocked pay_in=%s provider=%s bank=%s attempt=%s/%s",
            getattr(pay_in, "id", None),
            provider_name,
            bank,
            attempt,
            limit,
        )
        trace_log(
            pay_in=pay_in,
            direction=Direction.ROUTING,
            body={
                "provider": provider_name,
                "bank": bank,
                "attempt": attempt,
                "limit": limit,
                "rejected": "georgian_bank",
            },
            note="georgian bank rejected, retry",
        )
        cancel_psp_if_linked(pay_in)
        scrub_psp_sessions(pay_in, bank=bank, attempt=attempt)
    return False


def try_psp_provider_fallback(pay_in: Any, *, failed_provider: str) -> bool:
    """Protocol/ExpayOne не выдал реквизиты — пробуем другой PSP с активной группой."""
    import time

    from payments.payin_trace import Direction, trace_log

    failed_trader_id = None
    routed = payin_routed_group(pay_in)
    if routed is not None:
        failed_trader_id = routed.trader_id

    candidates = list(_iter_psp_fallback_candidates(pay_in, exclude_trader_id=failed_trader_id))
    cand_rows = []
    for provider_name, _attach, detail in candidates:
        trader = detail.group.trader if detail and detail.group else None
        uname = trader.user.username if trader and getattr(trader, "user", None) else None
        cand_rows.append({
            "provider": provider_name,
            "trader": uname,
            "priority": psp_routing_priority_for_trader(trader),
            "group_id": str(detail.group_id) if detail else None,
            "balance_usdt": (
                str(trader.balance_usdt.amount)
                if trader and getattr(trader, "balance_usdt", None)
                else None
            ),
        })
    trace_log(
        pay_in=pay_in,
        direction=Direction.ROUTING,
        body={
            "failed_provider": failed_provider,
            "exclude_trader_id": failed_trader_id,
            "candidates": cand_rows,
        },
        note="psp fallback candidates",
    )

    from payments.payin_limits import begin_provider_call, trace_budget_stop

    for provider_name, attach, detail in candidates:
        if not begin_provider_call():
            trace_budget_stop(pay_in)
            break
        _swap_inorder_payment_details(pay_in, detail, pay_in.amount)
        started = time.monotonic()
        result = _attach_until_bank_allowed(pay_in, attach, provider_name or "")
        elapsed_ms = int((time.monotonic() - started) * 1000)
        has_req = _payin_has_psp_requisite(pay_in) if result is True else False
        trace_log(
            pay_in=pay_in,
            direction=Direction.ROUTING,
            body={
                "provider": provider_name,
                "success": result is True,
                "has_requisite": has_req,
                "fallback": True,
                "elapsed_ms": elapsed_ms,
            },
            note="psp provider fallback",
        )
        # attach() уже проверил ответ PSP; не полагаемся только на reverse OneToOne cache pay_in
        if result is True:
            pay_in.refresh_from_db()
            if getattr(pay_in, "order_id", None):
                pay_in.order.refresh_from_db()
            logger.info(
                "PSP fallback ok pay_in_id=%s failed=%s used=%s has_requisite=%s",
                pay_in.id,
                failed_provider,
                provider_name,
                _payin_has_psp_requisite(pay_in),
            )
            return True
    return False


def try_human_trader_fallback(pay_in: Any, *, failed_provider: str, force: bool = False) -> bool:
    """psp_first: PSP отказал → живая команда. mostbet после Patriot, aggrepay после Astrum.

    Локальный KGS у melbet/melbet_test: после отказа провайдеров — только тестовый трейдер.
    """
    from basics.models import PaymentDetails
    from payments.deal_margin import margin_ok_for_group
    from payments.payin_trace import Direction, trace_log
    from trade.models import InOrder
    from trade.routing.base import route
    from trade.routing.deal_spacing import group_skip_reason_for_deal_spacing
    from trade.routing.fair_pick import pick_least_loaded_detail

    order = getattr(pay_in, "order", None)
    if order is None or order.solution_id is None:
        return False
    merchant = getattr(order.solution, "merchant", None)
    ps = pay_in.payment_system
    from payments.payin_remap import local_kzt_cascade_for
    from merchant.kzt_settlement import (
        is_melbet_kgs_test_trader_username,
        melbet_kgs_test_trader_username,
        uses_melbet_kgs_test_requisites,
    )

    kgs_test = uses_melbet_kgs_test_requisites(merchant, ps)
    if not force and pipaym_c2ckzt_asterisk_only(merchant, ps):
        return False
    if not force and local_kzt_cascade_for(merchant, ps) is not None:
        return False
    psp_first = merchant_wants_psp_first(merchant, payment_system=ps)
    if not force and not psp_first and not kgs_test:
        return False
    # На локальном KGS у Melbet живые команды не подмешиваем: только тестовый трейдер.
    test_only = bool(kgs_test and not psp_first and not force)

    amount = pay_in.amount
    traffic = order.solution.traffic
    if ps is None or traffic is None or amount is None:
        return False

    usd_amount = order.usd_amount or (amount / ps.get_rate())
    try:
        router = route(ps)
        options = router.get_possible_options_in(None, ps, amount, traffic, usd_amount)
    except Exception:
        logger.exception("human fallback options failed pay_in=%s", getattr(pay_in, "id", None))
        return False

    human_groups = [
        g
        for g in sort_groups_for_routing(
            options.select_related(
                "trader",
                "trader__user",
                "trader__team",
                "trader__balance_usdt",
                "payment_system",
            ),
            amount,
            merchant=merchant,
            payment_system=ps,
        )
        if not is_psp_trader(g.trader) and not is_preferred_payin_psp(g.trader)
    ]
    active_orders = InOrder.objects.filter(
        status__name__in=["New", "Money sent by user"],
        amount=amount,
        solution__payment_system=ps,
    )
    active_details = PaymentDetails.objects.filter(inorders__in=active_orders)

    skipped = []
    test_name = melbet_kgs_test_trader_username()
    for group in human_groups:
        uname = _group_username(group)
        if test_only and uname != test_name:
            continue
        if is_melbet_kgs_test_trader_username(uname) and not kgs_test:
            skipped.append({"trader": uname, "skip": "melbet_kgs_test_other_merchant"})
            continue
        from payments.moonx_test_requisites import moonx_test_detail_allowed

        if not moonx_test_detail_allowed(uname, merchant, ps):
            skipped.append({"trader": uname, "skip": "moonx_test_other_merchant"})
            continue
        spacing_skip = group_skip_reason_for_deal_spacing(group, amount)
        if spacing_skip:
            skipped.append({"trader": uname, "skip": spacing_skip})
            continue
        margin_ok, margin_skip = margin_ok_for_group(
            group,
            amount=amount,
            payment_system=ps,
            merchant=merchant,
            cross_border_currency=getattr(pay_in, "cross_border_currency", "") or "",
        )
        if not margin_ok:
            skipped.append({"trader": uname, "skip": margin_skip or "margin_low"})
            continue
        details_base = PaymentDetails.objects.filter(
            group=group,
            status=1,
            sberpay_enabled=False,
            sbp_enabled=False,
        ).exclude(id__in=active_details)
        ps_name = (getattr(ps, "name", None) or "").strip().upper()
        if ps_name == "PHONEKGS":
            available = details_base.exclude(phone__isnull=True).exclude(phone="")
        elif ps_name == "QRKGS":
            available = details_base.exclude(qr_payload__isnull=True).exclude(qr_payload="")
        else:
            available = details_base.filter(card_number__isnull=False)
        from payments.georgian_banks import exclude_georgian_human_details

        available, georgian_blocked = exclude_georgian_human_details(available, merchant)
        if not available.exists():
            skipped.append({
                "trader": uname,
                "skip": "georgian_bank" if georgian_blocked else "no_free_card",
            })
            continue
        group_ps = group.payment_system
        group_rate = group_ps.get_rate() if group_ps else None
        if group_rate:
            usd_needed = amount / group_rate
            if not trader_covers_inflow(group.trader, usd_needed):
                skipped.append({"trader": uname, "skip": "usd_for_group_ps"})
                continue
        detail = pick_least_loaded_detail(available)
        if detail is None:
            continue
        _swap_inorder_payment_details(pay_in, detail, amount)
        trace_log(
            pay_in=pay_in,
            direction=Direction.ROUTING,
            body={
                "failed_provider": failed_provider,
                "human_trader": uname,
                "group_id": str(group.id),
                "detail_id": str(detail.id),
                "skipped": skipped[:20],
            },
            note="human trader fallback after psp",
        )
        logger.info(
            "Human fallback ok pay_in_id=%s failed_psp=%s trader=%s",
            pay_in.id,
            failed_provider,
            uname,
        )
        return True

    trace_log(
        pay_in=pay_in,
        direction=Direction.ROUTING,
        body={"failed_provider": failed_provider, "skipped": skipped[:40]},
        note="human trader fallback exhausted",
    )
    return False


def try_attach_psp_sessions(pay_in: Any) -> None:
    """Реквизит от PSP-трейдера → один запрос к его API; нет реквизитов в ответе → Cannot process."""
    from payments.payin_trace import Direction, trace_log

    first_provider = None
    should_log = False
    try:
        order = getattr(pay_in, "order", None)
        if order is None or order.payment_details is None:
            return
        if not payin_requires_psp_api_requisites(pay_in):
            return
        should_log = True
        trader = order.payment_details.group.trader

        from payments.payin_limits import begin_provider_call, trace_budget_stop

        if not begin_provider_call():
            trace_budget_stop(pay_in)
            mark_inorder_cannot_process_from_psp_api(pay_in, provider="cascade_limit")
            return

        if not payin_routed_group_matches_ps(pay_in):
            logger.error(
                "PSP attach skipped: routed group PS mismatch pay_in_id=%s ps=%s",
                pay_in.id,
                pay_in.payment_system.name if pay_in.payment_system else None,
            )
            mark_inorder_cannot_process_from_psp_api(pay_in, provider="routing_mismatch")
            return

        if not payin_routed_psp_group_active(pay_in):
            logger.error("PSP attach skipped: virtual group inactive pay_in_id=%s", pay_in.id)
            mark_inorder_cannot_process_from_psp_api(pay_in, provider="group_inactive")
            return

        provider_name, attach = _psp_provider_for_trader(trader)
        first_provider = provider_name or "no_handler"
        if attach is None:
            logger.error(
                "PSP attach handler missing pay_in_id=%s trader=%s — fallback to other PSP",
                pay_in.id,
                trader.user.username if getattr(trader, "user", None) else trader.pk,
            )
            trace_log(
                pay_in=pay_in,
                direction=Direction.ROUTING,
                body={"provider": "no_handler", "success": False, "trader": getattr(getattr(trader, "user", None), "username", None)},
                note="psp provider api",
            )
            if try_psp_provider_fallback(pay_in, failed_provider="no_handler"):
                return
            if try_human_trader_fallback(pay_in, failed_provider="no_handler"):
                return
            mark_inorder_cannot_process_from_psp_api(pay_in, provider="no_handler")
            return

        import time

        started = time.monotonic()
        try:
            result = _attach_until_bank_allowed(pay_in, attach, provider_name or "")
        except Exception:  # noqa: BLE001
            logger.exception(
                "PSP attach raised pay_in_id=%s provider=%s — fallback",
                pay_in.id,
                provider_name,
            )
            result = False
        elapsed_ms = int((time.monotonic() - started) * 1000)
        trace_log(
            pay_in=pay_in,
            direction=Direction.ROUTING,
            body={"provider": provider_name, "success": result is True, "elapsed_ms": elapsed_ms},
            note="psp provider api",
        )
        if result is True:
            pay_in.refresh_from_db()
            if getattr(pay_in, "order_id", None):
                pay_in.order.refresh_from_db()
            return

        from payments.georgian_banks import psp_rejected_georgian_bank

        rejected_georgian = psp_rejected_georgian_bank(pay_in)
        if provider_name == "payplat" and not rejected_georgian:
            try:
                from payments.admin_alerts import note_payplat_issuance_failure

                note_payplat_issuance_failure(
                    pay_in,
                    reason=psp_create_failure_reason_internal(pay_in) or "payplat_attach_failed",
                )
            except Exception:  # noqa: BLE001
                logger.exception("payplat issuance alert failed pay_in=%s", getattr(pay_in, "id", None))

        # Astrum/любой PSP отказал (False) или упал исключением — спускаемся по каскаду.
        failed = provider_name or "unknown"
        if try_psp_provider_fallback(pay_in, failed_provider=failed):
            return
        # mostbet: после PSP — живые трейдеры (patriot → traders).
        # artur_kids: после отказа по грузинскому банку тоже ищем живую карту другого банка.
        if try_human_trader_fallback(pay_in, failed_provider=failed, force=rejected_georgian):
            return

        mark_inorder_cannot_process_from_psp_api(pay_in, provider=provider_name)
    finally:
        if should_log:
            _log_preferred_session_outcome(pay_in, first_provider=first_provider)


def _log_preferred_session_outcome(pay_in, *, first_provider: str | None) -> None:
    """Нет сессии = API не звали. Сессия с amount_currently_unavailable = отказ провайдера по сумме."""
    if pay_in is None or not getattr(pay_in, "id", None):
        return
    from payments.models import GipayPayInSession, PayplatPayInSession

    has_pp = PayplatPayInSession.objects.filter(pay_in=pay_in).exists()
    has_gp = GipayPayInSession.objects.filter(pay_in=pay_in).exists()
    if not has_pp:
        logger.warning(
            "PAYPLAT_NO_SESSION pay_in=%s first_slot=%s — сессии нет: API PayPlat не вызывался. "
            "Это не отказ PayPlat по лимиту/сумме (тогда была бы сессия amount_currently_unavailable). "
            "Смотри строку PAYPLAT_STATUS / PAYPLAT_NO_SESSION reason= в логе этой заявки.",
            pay_in.id,
            first_provider or "?",
        )
    if not has_gp and not has_pp:
        logger.warning(
            "GIPAY_NO_SESSION pay_in=%s first_slot=%s — сессии нет: API GiPay тоже не вызывался.",
            pay_in.id,
            first_provider or "?",
        )


def _payin_has_psp_requisite(pay_in: Any) -> bool:
    return requisite_payload_has_fields(requisite_for_payin(pay_in))


def cancel_psp_if_linked(pay_in: Any) -> None:
    from payments import fairpay_client as fc
    from payments import expayone_client as ec
    from payments import protocol_client as pc
    from payments import playments_client as plc
    from payments import concored_client as cc
    from payments import bitzone_client as bzc
    from payments import plutus_client as pltc
    from payments import astrum_client as asc
    from payments import syndicate_client as syc
    from payments import gipay_client as gpc
    from payments import visionx_client as vxc
    from payments import payplat_client as ppc
    from payments import layerone_client as loc
    from payments import patriotpay_client as ppc2
    from payments import prochub_client as prhc
    from payments import nexus_client as nxc
    from payments import prisma_client as pric
    from payments import grx_client as grxc
    from payments import triada_client as trc

    fc.fairpay_cancel_if_linked(pay_in)
    ec.expayone_cancel_if_linked(pay_in)
    pc.protocol_cancel_if_linked(pay_in)
    plc.playments_cancel_if_linked(pay_in)
    cc.concored_cancel_if_linked(pay_in)
    bzc.bitzone_cancel_if_linked(pay_in)
    pltc.plutus_cancel_if_linked(pay_in)
    asc.astrum_cancel_if_linked(pay_in)
    syc.syndicate_cancel_if_linked(pay_in)
    gpc.gipay_cancel_if_linked(pay_in)
    vxc.visionx_cancel_if_linked(pay_in)
    ppc.payplat_cancel_if_linked(pay_in)
    loc.layerone_cancel_if_linked(pay_in)
    ppc2.patriotpay_cancel_if_linked(pay_in)
    prhc.prochub_cancel_if_linked(pay_in)
    nxc.nexus_cancel_if_linked(pay_in)
    pric.prisma_cancel_if_linked(pay_in)
    grxc.grx_cancel_if_linked(pay_in)
    trc.triada_cancel_if_linked(pay_in)


def _norm_webhook_status(raw) -> str:
  """PSP status field may be str, bool (GiPay: true/false), or absent — use state separately."""
  if raw is None:
    return ""
  if isinstance(raw, bool):
    return "true" if raw else "false"
  return str(raw).strip().lower().replace("-", "_")


def parse_psp_webhook_paid_amount(body: dict | None) -> Decimal | None:
    """Фактически оплаченная сумма из callback PSP (Protocol: amount / result.amount)."""
    if not isinstance(body, dict):
        return None

    from payments.payplat_client import payplat_is_webhook_body, payplat_webhook_paid_amount
    from payments.patriotpay_client import patriotpay_is_webhook_body, patriotpay_webhook_paid_amount
    from payments.visionx_client import visionx_is_webhook_body, visionx_webhook_paid_amount
    from payments.prochub_client import prochub_is_webhook_body, prochub_webhook_paid_amount
    from payments.nexus_client import nexus_is_webhook_body, nexus_webhook_paid_amount
    from payments.prisma_client import prisma_is_webhook_body, prisma_webhook_paid_amount

    if payplat_is_webhook_body(body):
        return payplat_webhook_paid_amount(body)
    if prisma_is_webhook_body(body):
        paid = prisma_webhook_paid_amount(body)
        if paid is not None:
            return paid
    if nexus_is_webhook_body(body):
        paid = nexus_webhook_paid_amount(body)
        if paid is not None:
            return paid
    if prochub_is_webhook_body(body):
        paid = prochub_webhook_paid_amount(body)
        if paid is not None:
            return paid
    if patriotpay_is_webhook_body(body):
        paid = patriotpay_webhook_paid_amount(body)
        if paid is not None:
            return paid
    if visionx_is_webhook_body(body):
        return visionx_webhook_paid_amount(body)

    def _positive_decimal(raw) -> Decimal | None:
        if raw is None:
            return None
        try:
            val = Decimal(str(raw).strip().replace(",", "."))
        except (InvalidOperation, ValueError, TypeError):
            return None
        return val if val > 0 else None

    status = _norm_webhook_status(body.get("status"))
    # Bitzone: после спора приходит re_calculation с фактической суммой в dispute* полях.
    if status in ("re_calculation", "recalculation", "closed", "dispute"):
        for key in ("disputeTraderFiatAmount", "disputeMerchantFiatAmount"):
            paid = _positive_decimal(body.get(key))
            if paid is not None:
                return paid

    candidates: list[Any] = []
    for key in (
        "FactSum",
        "fact_sum",
        "OutSum",
        "outSum",
        "received_amount",
        "disputeTraderFiatAmount",
        "disputeMerchantFiatAmount",
        "fiatAmount",
        "amount_fiat",
        "amount",
        "paidAmount",
        "paid_amount",
        "transferredAmount",
        "requestedAmount",
        "amount_num",
    ):
        if body.get(key) is not None:
            candidates.append(body.get(key))
    result = body.get("result")
    if isinstance(result, dict):
        for key in (
            "amount",
            "paidAmount",
            "paid_amount",
            "transferredAmount",
            "requestedAmount",
            "quotedAmountMinor",
            "requestedAmountMinor",
        ):
            if result.get(key) is not None:
                candidates.append(result.get(key))
    invoice = body.get("invoice")
    if isinstance(invoice, dict):
        for key in ("fiat_amount", "fiatAmount", "amount"):
            if invoice.get(key) is not None:
                candidates.append(invoice.get(key))
    factor = 1
    try:
        from django.conf import settings

        factor = int(getattr(settings, "CONCORDED_AMOUNT_MINOR_FACTOR", 1) or 1)
    except (TypeError, ValueError):
        factor = 1
    for raw in candidates:
        try:
            val = Decimal(str(raw).strip())
        except (InvalidOperation, ValueError, TypeError):
            continue
        if val > 0:
            if factor > 1 and val == val.to_integral_value():
                val = val / Decimal(factor)
            return val
    return None


def psp_webhook_is_recalculation(body: dict | None) -> bool:
    if not isinstance(body, dict):
        return False
    statuses = [body.get("status")]
    invoice = body.get("invoice")
    if isinstance(invoice, dict):
        statuses.append(invoice.get("status"))
    return any(_norm_webhook_status(raw) in ("re_calculation", "recalculation", "recalculated") for raw in statuses)


def psp_success_webhook_allows_completed_recalc(webhook_body: dict | None) -> bool:
    """PayPlat / Bitzone / VisionX: повторный success после Completed можно применить как перерасчёт."""
    if not isinstance(webhook_body, dict):
        return False
    if psp_webhook_is_recalculation(webhook_body):
        return True
    from payments.bitzone_client import bitzone_success_webhook_allows_completed_recalc
    from payments.gipay_client import gipay_success_webhook_allows_completed_recalc
    from payments.layerone_client import layerone_success_webhook_allows_completed_recalc
    from payments.payplat_client import payplat_success_webhook_allows_completed_recalc
    from payments.patriotpay_client import patriotpay_success_webhook_allows_completed_recalc
    from payments.visionx_client import visionx_success_webhook_allows_completed_recalc
    from payments.prochub_client import prochub_success_webhook_allows_completed_recalc
    from payments.nexus_client import nexus_success_webhook_allows_completed_recalc
    from payments.prisma_client import prisma_success_webhook_allows_completed_recalc

    return (
        payplat_success_webhook_allows_completed_recalc(webhook_body)
        or bitzone_success_webhook_allows_completed_recalc(webhook_body)
        or visionx_success_webhook_allows_completed_recalc(webhook_body)
        or patriotpay_success_webhook_allows_completed_recalc(webhook_body)
        or gipay_success_webhook_allows_completed_recalc(webhook_body)
        or layerone_success_webhook_allows_completed_recalc(webhook_body)
        or prochub_success_webhook_allows_completed_recalc(webhook_body)
        or nexus_success_webhook_allows_completed_recalc(webhook_body)
        or prisma_success_webhook_allows_completed_recalc(webhook_body)
    )


def handle_psp_success_webhook(order, webhook_body: dict | None) -> str:
    """
    Обработка success webhook PSP.
    Возвращает: completed | recalculated | idempotent.
    """
    from trade.models import InOrder

    if not isinstance(order, InOrder):
        raise ValidationError({"error": "no_inorder"})

    paid_amount = parse_psp_webhook_paid_amount(webhook_body)
    state = order.status.name if order.status else None
    if state == "Completed":
        from payments.bitzone_client import bitzone_completed_recalc_paid_amount

        try:
            bz_paid = bitzone_completed_recalc_paid_amount(webhook_body, order.amount)
            if bz_paid is not None:
                paid_amount = bz_paid
            allow_recalc = psp_success_webhook_allows_completed_recalc(webhook_body)
            paid_q = paid_amount.quantize(Decimal("0.01")) if paid_amount is not None else None
            order_q = Decimal(str(order.amount or 0)).quantize(Decimal("0.01"))
            if allow_recalc and paid_q and paid_q != order_q:
                old_amount = order.amount
                if order.apply_psp_completed_recalc(paid_amount):
                    logger.info(
                        "PSP completed recalc order_id=%s old=%s new=%s",
                        order.pk,
                        old_amount,
                        paid_amount,
                    )
                    return "recalculated"
            return "idempotent"
        except ValidationError as exc:
            logger.warning(
                "PSP success webhook: completed order_id=%s recalc skipped detail=%s",
                order.pk,
                getattr(exc, "detail", exc),
            )
            return "idempotent"

    order.complete_from_psp_success(paid_amount)
    return "completed"


def complete_inorder_from_psp_webhook(order, webhook_body: dict | None) -> None:
    handle_psp_success_webhook(order, webhook_body)


def mark_inorder_cannot_process_from_psp_api(pay_in: Any, *, provider: str | None = None) -> None:
    """API PSP не выдал реквизиты → InOrder Cannot process (для саппорта), PayIn Declined."""
    from payments.models import PayIn
    from payments.payin_trace import Direction, trace_log, trace_routing_result
    from trade.models import InOrder, InOrderStatus

    order = getattr(pay_in, "order", None)
    if order is None:
        return

    pay_in_id = pay_in.pk
    with transaction.atomic():
        od = InOrder.objects.select_for_update().get(pk=order.pk)
        if not od.status or od.status.name != "New":
            return
        if od.payment_details_id:
            od.decrease_current_volume()
            od.unfreeze("PSP API failed — Cannot process")
        od.payment_details = None
        od.status = InOrderStatus.objects.get(name="Cannot process")
        od.updated_date = timezone.now()
        od.save(update_fields=["payment_details", "status", "updated_date"])

        pi = PayIn.objects.select_for_update().get(pk=pay_in_id)
        if pi.status and pi.status.name != "Declined":
            decline_payin(pi, send_callback=False)

    pay_in.refresh_from_db()
    order.refresh_from_db()
    trace_routing_result(
        pay_in,
        order,
        note=f"psp api failed provider={provider}",
    )
    trace_log(
        pay_in=pay_in,
        direction=Direction.ROUTING,
        body={"psp_provider": provider, "result": "cannot_process"},
        note="psp provider api failed",
    )
    logger.warning(
        "PSP API → Cannot process pay_in_id=%s provider=%s detail=%s",
        pay_in.id,
        provider,
        psp_create_failure_reason_internal(pay_in),
    )


def mark_inorder_cannot_process_from_psp_cascade(pay_in: Any, *, tried_providers: list[str] | None = None) -> None:
    """Deprecated alias — см. mark_inorder_cannot_process_from_psp_api."""
    provider = (tried_providers or [None])[0]
    mark_inorder_cannot_process_from_psp_api(pay_in, provider=provider)


def cancel_inorder_on_psp_create_failed(order) -> None:
    """Отмена InOrder при ошибке PSP без колбека мерчанту (колбек шлёт только PayIn.declined())."""
    from trade.models import InOrderStatus

    if order is None or not order.status or order.status.name != "New":
        return
    status = InOrderStatus.objects.get(name="Cancelled")
    order.status = status
    order.updated_date = timezone.now()
    order.decrease_current_volume()
    order.save()
    order.unfreeze("In-order cancelled (PSP create failed)")


def _extract_upstream_error(payload: dict) -> str | None:
    """Только для внутренних логов / diagnose_payin — не отдавать мерчанту."""
    top_message = payload.get("message")
    if top_message and str(top_message).strip():
        top_message = str(top_message).strip()
    detail = payload.get("detail")
    if detail and str(detail).strip():
        return str(detail).strip()
    err = payload.get("error")
    if isinstance(err, dict):
        parts = [err.get("message"), err.get("details")]
        parts = [str(p).strip() for p in parts if p]
        if parts:
            return ": ".join(parts)
        if err.get("code") is not None:
            return f"upstream error code {err['code']}"
    if top_message and err and not isinstance(err, dict):
        return f"{top_message} ({err})"
    if top_message:
        return top_message
    if err:
        return str(err)
    return None


# Коды для мерчанта — без имён PSP и без текста upstream API.
MERCHANT_DECLINE_MESSAGES = {
    "routing_unavailable": (
        "Не удалось выдать платёжные реквизиты для указанной суммы и метода оплаты."
    ),
    "requisites_unavailable": (
        "Временно нет доступных реквизитов для этой суммы. Повторите позже или измените сумму."
    ),
    "requisites_empty_response": (
        "Не удалось получить реквизиты для оплаты. Повторите запрос позже."
    ),
}


def classify_payin_decline(pay_in: Any) -> str:
    """Внутренняя классификация отказа (без PII upstream)."""
    from payments.models import (
        AstrumPayInSession,
        BitzonePayInSession,
        BotonpayPayInSession,
        ConcoredPayInSession,
        ExpayonePayInSession,
        FairpayPayInSession,
        PaymapPayInSession,
        PlaymentsPayInSession,
        PlutusPayInSession,
        SyndicatePayInSession,
        ProtocolPayInSession,
        GipayPayInSession,
        LayeronePayInSession,
        VisionxPayInSession,
        PatriotpayPayInSession,
        PayplatPayInSession,
        ProchubPayInSession,
        NexusPayInSession,
        PrismaPayInSession,
    )

    order = getattr(pay_in, "order", None)
    if order is not None and order.status and order.status.name == "Cannot process":
        return "routing_unavailable"

    for model in (
        ExpayonePayInSession,
        FairpayPayInSession,
        ProtocolPayInSession,
        LayeronePayInSession,
        GipayPayInSession,
        VisionxPayInSession,
        PatriotpayPayInSession,
        PayplatPayInSession,
        ProchubPayInSession,
        NexusPayInSession,
        PrismaPayInSession,
        PlaymentsPayInSession,
        ConcoredPayInSession,
        PaymapPayInSession,
        BitzonePayInSession,
        PlutusPayInSession,
        AstrumPayInSession,
        SyndicatePayInSession,
        BotonpayPayInSession,
    ):
        try:
            session = model.objects.get(pay_in=pay_in)
        except model.DoesNotExist:
            continue
        cr = session.create_response or {}
        if not isinstance(cr, dict):
            continue
        if cr.get("error") in (
            "no_payment_detail_in_response",
            "no_credentials_in_response",
            "no_free_requisites",
            "amount_currently_unavailable",
            "requisite_currency_mismatch",
        ):
            return "requisites_empty_response"
        if _extract_upstream_error(cr):
            return "requisites_unavailable"
        upstream = cr.get("upstream")
        if isinstance(upstream, dict) and _extract_upstream_error(upstream):
            return "requisites_unavailable"
    return "requisites_unavailable"


def psp_create_failure_reason_internal(pay_in: Any) -> str:
    """Подробности для логов и manage.py diagnose_payin (не API мерчанта)."""
    from payments.models import (
        AstrumPayInSession,
        BitzonePayInSession,
        BotonpayPayInSession,
        ConcoredPayInSession,
        ExpayonePayInSession,
        FairpayPayInSession,
        PaymapPayInSession,
        PlaymentsPayInSession,
        PlutusPayInSession,
        SyndicatePayInSession,
        ProtocolPayInSession,
        GipayPayInSession,
        LayeronePayInSession,
        VisionxPayInSession,
        PatriotpayPayInSession,
        PayplatPayInSession,
        ProchubPayInSession,
        NexusPayInSession,
        PrismaPayInSession,
    )

    code = classify_payin_decline(pay_in)
    parts = [f"code={code}"]

    order = getattr(pay_in, "order", None)
    if order is not None and order.status:
        parts.append(f"in_order_status={order.status.name}")

    for model, label in (
        (ExpayonePayInSession, "expayone"),
        (FairpayPayInSession, "fairpay"),
        (ProtocolPayInSession, "protocol"),
        (LayeronePayInSession, "layerone"),
        (GipayPayInSession, "gipay"),
        (VisionxPayInSession, "visionx"),
        (PatriotpayPayInSession, "patriotpay"),
        (ProchubPayInSession, "prochub"),
        (NexusPayInSession, "nexus"),
        (PrismaPayInSession, "prisma"),
        (PayplatPayInSession, "payplat"),
        (PlaymentsPayInSession, "playments"),
        (ConcoredPayInSession, "concored"),
        (PaymapPayInSession, "paymap"),
        (BitzonePayInSession, "bitzone"),
        (PlutusPayInSession, "plutus"),
        (AstrumPayInSession, "astrum"),
        (SyndicatePayInSession, "syndicate"),
        (BotonpayPayInSession, "botonpay"),
    ):
        try:
            session = model.objects.get(pay_in=pay_in)
        except model.DoesNotExist:
            continue
        cr = session.create_response or {}
        if isinstance(cr, dict) and cr:
            detail = _extract_upstream_error(cr)
            if not detail and cr.get("error"):
                detail = str(cr.get("error"))
            upstream = cr.get("upstream")
            if not detail and isinstance(upstream, dict):
                detail = _extract_upstream_error(upstream)
            if detail:
                parts.append(f"{label}={detail[:500]}")
            elif cr:
                parts.append(f"{label}_response=present")
    return " | ".join(parts)


def merchant_decline_payload(pay_in: Any) -> dict[str, str]:
    code = classify_payin_decline(pay_in)
    payload = {
        "error": MERCHANT_DECLINE_MESSAGES.get(code, MERCHANT_DECLINE_MESSAGES["requisites_unavailable"]),
        "error_code": code,
        "pay_in_id": str(pay_in.id),
    }
    order = pay_in.order
    if order is not None:
        payload["in_order_id"] = str(order.id)
    return payload


def psp_create_failure_reason(pay_in: Any) -> str:
    """Сообщение для мерчанта — без имён PSP и без upstream-текста."""
    code = classify_payin_decline(pay_in)
    return MERCHANT_DECLINE_MESSAGES.get(code, MERCHANT_DECLINE_MESSAGES["requisites_unavailable"])


_PSP_SESSION_PROVIDER_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("payments.models.ExpayonePayInSession", "expayone", "provider_order_id"),
    ("payments.models.FairpayPayInSession", "fairpay", "provider_order_id"),
    ("payments.models.ProtocolPayInSession", "protocol", "provider_payment_id"),
    ("payments.models.LayeronePayInSession", "layerone", "provider_payment_id"),
    ("payments.models.GipayPayInSession", "gipay", "provider_payment_id"),
    ("payments.models.VisionxPayInSession", "visionx", "provider_invoice_id"),
    ("payments.models.PatriotpayPayInSession", "patriotpay", "provider_invoice_id"),
    ("payments.models.ProchubPayInSession", "prochub", "provider_invoice_id"),
    ("payments.models.NexusPayInSession", "nexus", "provider_order_id"),
    ("payments.models.PrismaPayInSession", "prisma", "provider_order_id"),
    ("payments.models.PayplatPayInSession", "payplat", "provider_order_id"),
    ("payments.models.PlaymentsPayInSession", "playments", "provider_deposit_id"),
    ("payments.models.ConcoredPayInSession", "concored", "provider_payment_id"),
    ("payments.models.PaymapPayInSession", "paymap", "provider_invoice_id"),
    ("payments.models.BitzonePayInSession", "bitzone", "provider_transaction_id"),
    ("payments.models.PlutusPayInSession", "plutus", "provider_trade_uuid"),
    ("payments.models.AstrumPayInSession", "astrum", "provider_deal_id"),
    ("payments.models.TriadaPayInSession", "triada", "provider_invoice_id"),
    ("payments.models.FynzahPayInSession", "fynzah", "provider_payment_id"),
    ("payments.models.SyndicatePayInSession", "syndicate", "provider_order_id"),
    ("payments.models.BotonpayPayInSession", "botonpay", "provider_deal_uuid"),
)


def _botonpay_deal_uuid_from_session(session) -> str:
    deal_uuid = (getattr(session, "provider_deal_uuid", None) or "").strip()
    if deal_uuid:
        return deal_uuid
    wh = getattr(session, "last_webhook_payload", None) or {}
    if isinstance(wh, dict):
        for key in ("deal_uuid", "deal_id"):
            raw = wh.get(key)
            if raw:
                return str(raw).strip()
    cr = getattr(session, "create_response", None) or {}
    if isinstance(cr, dict):
        deal = cr.get("deal") if isinstance(cr.get("deal"), dict) else cr
        if isinstance(deal, dict):
            for key in ("deal_uuid", "deal_id", "id"):
                raw = deal.get(key)
                if raw:
                    return str(raw).strip()
    return ""


def psp_external_reference(pay_in: Any) -> dict[str, str] | None:
    """ID заявки у PSP для сверки (BotonPay deal_uuid, Bitzone id, …)."""
    if pay_in is None:
        return None
    pay_in_id = str(getattr(pay_in, "id", pay_in))

    for model_path, provider, field_name in _PSP_SESSION_PROVIDER_FIELDS:
        module_name, class_name = model_path.rsplit(".", 1)
        import importlib

        model = getattr(importlib.import_module(module_name), class_name)
        try:
            session = model.objects.filter(pay_in_id=pay_in_id).order_by("-id").first()
        except Exception:
            logger.exception("psp_external_reference lookup failed provider=%s", provider)
            continue
        if session is None:
            continue

        if provider == "botonpay":
            ext_id = _botonpay_deal_uuid_from_session(session)
        else:
            ext_id = (getattr(session, field_name, None) or "").strip()

        if not ext_id:
            continue
        return {
            "psp_provider": provider,
            "psp_provider_order_id": ext_id,
            "platform_pay_in_id": pay_in_id,
        }
    return None


def psp_external_references_for_pay_in_ids(pay_in_ids: list) -> dict[str, dict[str, str]]:
    """Batch lookup для экспорта: pay_in_id -> psp_external_reference dict."""
    if not pay_in_ids:
        return {}
    id_set = {str(x) for x in pay_in_ids}
    out: dict[str, dict[str, str]] = {}

    for model_path, provider, field_name in _PSP_SESSION_PROVIDER_FIELDS:
        module_name, class_name = model_path.rsplit(".", 1)
        import importlib

        model = getattr(importlib.import_module(module_name), class_name)
        rows = model.objects.filter(pay_in_id__in=id_set).values(
            "pay_in_id", field_name, "last_webhook_payload", "create_response"
        )
        for row in rows:
            pid = str(row["pay_in_id"])
            if pid in out:
                continue
            if provider == "botonpay":
                class _S:
                    pass

                s = _S()
                s.provider_deal_uuid = row.get(field_name) or ""
                s.last_webhook_payload = row.get("last_webhook_payload")
                s.create_response = row.get("create_response")
                ext_id = _botonpay_deal_uuid_from_session(s)
            else:
                ext_id = (row.get(field_name) or "").strip()
            if ext_id:
                out[pid] = {
                    "psp_provider": provider,
                    "psp_provider_order_id": ext_id,
                    "platform_pay_in_id": pid,
                }
    return out


def get_payin_decline_payload(pay_in: Any) -> dict | None:
    """Если PayIn Declined или PSP без реквизитов — payload для ответа мерчанту (без raise)."""
    pay_in.refresh_from_db()
    ensure_psp_payin_requisites_or_decline(pay_in)
    pay_in.refresh_from_db()
    if pay_in.status and pay_in.status.name == "Declined":
        return merchant_decline_payload(pay_in)
    return None


def ensure_payin_created_ok(pay_in: Any) -> Any:
    """После create + PSP: актуальный PayIn. Declined не бросает исключение — см. wrap_merchant_payin_create."""
    pay_in.refresh_from_db()
    if pay_in.status and pay_in.status.name == "Declined":
        logger.warning(
            "PayIn declined pay_in_id=%s merchant_order_id=%s detail=%s",
            pay_in.id,
            pay_in.merchant_order_id,
            psp_create_failure_reason_internal(pay_in),
        )
    return pay_in
