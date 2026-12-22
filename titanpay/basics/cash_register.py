"""Касса = активы − пассивы. День = MDR + FX-спред − комиссия PSP − агент − расходы бота.

Mostbet: available+frozen−rolling > 0 → пассив; < 0 → актив (держит наш rolling после сетла).
Команды-пополнения (CASH_REGISTER_OWED_TO_TRADERS): пассив + topups day/month + wallet.
On-chain USDT: CASH_REGISTER_TRC20_WALLET + CASH_REGISTER_EXTRA_WALLETS + WatchedDepositWallet трейдеров.
Маржа сделок на Balance type=2 — memo.platform_aggregator, не в A−L.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

from django.db.models import Case, Count, DecimalField, ExpressionWrapper, F, Q, Sum, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone

MSK = ZoneInfo("Europe/Moscow")
Q2 = Decimal("0.01")
ZERO = Decimal("0.00")
DEC = DecimalField(max_digits=32, decimal_places=2)


def money(raw) -> Decimal:
    return Decimal(str(raw or 0)).quantize(Q2, rounding=ROUND_HALF_UP)


def money_str(raw) -> str:
    return str(money(raw))


def _bal(obj, field: str) -> Decimal:
    rel = getattr(obj, field, None) if obj is not None else None
    if rel is None:
        return ZERO
    return money(getattr(rel, "amount", 0))


def c2ckzt_usdt_rate() -> Decimal:
    from basics.models import PaymentSystem

    ps = PaymentSystem.objects.filter(name="C2CKZT").only("usdt_exchange_rate").first()
    rate = money(getattr(ps, "usdt_exchange_rate", 0) if ps is not None else 0)
    return rate if rate > 0 else Decimal("1")


def kzt_to_usd(kzt, *, rate=None) -> Decimal:
    fx = c2ckzt_usdt_rate() if rate is None else money(rate)
    if fx <= 0:
        return ZERO
    return money(money(kzt) / fx)


def merchant_usdt_net(available, frozen, rolling) -> Decimal:
    """Mostbet: available − rolling. >0 мы должны мерчу, <0 предоплата нам."""
    return money(money(available) + money(frozen) - money(rolling))


def psp_held_usdt(available, frozen=0) -> Decimal:
    """Провайдеры, куда заливаем наперёд: в кассу модуль ЛК (деньги на их сайте)."""
    return money(abs(money(available) + money(frozen)))


def psp_deposit_owed(deposit, available) -> Decimal:
    """Остаток трафика по депозиту, который провайдер дал нам (PayPlat, Prochub)."""
    avail = money(available)
    return avail if avail > 0 else ZERO


def _name_set(setting: str, default: str) -> frozenset[str]:
    from django.conf import settings

    raw = getattr(settings, setting, None) or default
    return frozenset(part.strip() for part in str(raw).split(",") if part.strip())


def prepaid_to_psp_names() -> frozenset[str]:
    """PSP, куда заливаем наперёд → актив (|avail+frozen| в ЛК).

    Astrum (asterisk) всегда подмешиваем из ASTRUM_TRADER_USERNAME, даже если
    забыли дописать в CASH_REGISTER_PREPAID_TO_PSP.
    """
    from django.conf import settings

    names = set(
        _name_set(
            "CASH_REGISTER_PREPAID_TO_PSP",
            "gipay1,visionx1,bitzone1,patriot1,astrum_kzt",
        )
    )
    astrum = (getattr(settings, "ASTRUM_TRADER_USERNAME", None) or "astrum_kzt").strip()
    if astrum:
        names.add(astrum)
    # historical routing alias — если вдруг заведён отдельный user
    names.add("asterisk")
    return frozenset(names)


def deposit_from_psp_names() -> frozenset[str]:
    # layerone1: теперь мы должны им (пассив), не предоплата-актив.
    return _name_set("CASH_REGISTER_DEPOSIT_FROM_PSP", "payplat1,prochub1,layerone1")


def liability_merchant_names() -> frozenset[str]:
    return _name_set("CASH_REGISTER_LIABILITY_MERCHANTS", "alemkredit,pandapay,aggrepay")


def rolling_merchant_names() -> frozenset[str]:
    return _name_set("CASH_REGISTER_ROLLING_MERCHANTS", "mostbet")


def owed_to_trader_names() -> frozenset[str]:
    """Живые трейдеры: баланс + страховой депозит команды = пассив (долг им)."""
    return _name_set("CASH_REGISTER_OWED_TO_TRADERS", "resdfe,resdfe1,cryptohub,mnotka")


def trader_balance_owed(available, frozen=0) -> Decimal:
    """Сколько должны трейдеру по ЛК (только плюс; минус не наш долг)."""
    net = money(money(available) + money(frozen))
    return net if net > 0 else ZERO


_WALLET_CACHE: dict[str, tuple[Decimal, float]] = {}
_WALLET_CACHE_TTL_SEC = 120.0
_WALLET_DJANGO_CACHE_TTL = 6 * 60 * 60  # last-known-good across workers / 429 storms


def _manual_wallet_balances() -> dict[str, Decimal]:
    """CASH_REGISTER_WALLET_BALANCES=addr:123.45,addr2:67.89 — ручной pin при 429."""
    from django.conf import settings

    raw = (getattr(settings, "CASH_REGISTER_WALLET_BALANCES", None) or "").strip()
    out: dict[str, Decimal] = {}
    for part in raw.split(","):
        part = part.strip()
        if not part or ":" not in part:
            continue
        addr, amt = part.split(":", 1)
        addr = addr.strip()
        try:
            out[addr] = money(amt.strip())
        except Exception:
            continue
    return out


def _remember_wallet(address: str, amount: Decimal) -> None:
    import time

    _WALLET_CACHE[address] = (amount, time.monotonic())
    try:
        from django.core.cache import cache

        cache.set(f"cash_reg_wallet_usdt:{address}", str(amount), _WALLET_DJANGO_CACHE_TTL)
    except Exception:
        pass


def _recall_wallet(address: str) -> Decimal | None:
    import time

    cached = _WALLET_CACHE.get(address)
    if cached is not None and (time.monotonic() - cached[1]) < _WALLET_CACHE_TTL_SEC:
        return cached[0]
    try:
        from django.core.cache import cache

        raw = cache.get(f"cash_reg_wallet_usdt:{address}")
        if raw is not None:
            return money(raw)
    except Exception:
        pass
    if cached is not None:
        return cached[0]
    return None


_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def tron_address_payload(address: str) -> bytes:
    """Base58Check Tron address → 21 bytes, first byte 0x41."""
    import hashlib

    raw_addr = (address or "").strip()
    if not raw_addr:
        raise ValueError("empty tron address")
    n = 0
    for ch in raw_addr:
        n = n * 58 + _B58.index(ch)
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = 0
    for ch in raw_addr:
        if ch == "1":
            pad += 1
        else:
            break
    decoded = b"\x00" * pad + raw
    if len(decoded) < 5:
        raise ValueError("short tron address")
    payload, checksum = decoded[:-4], decoded[-4:]
    calc = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    if checksum != calc or len(payload) != 21 or payload[0] != 0x41:
        raise ValueError("bad tron address")
    return payload


def fetch_trc20_balance_of(wallet: str, contract: str, headers: dict | None = None) -> Decimal:
    """USDT balanceOf. Нужен, когда /v1/accounts отдаёт пустой data у неактивированного адреса."""
    import requests

    payload = tron_address_payload(wallet)
    parameter = payload[1:].hex().rjust(64, "0")
    response = requests.post(
        "https://api.trongrid.io/wallet/triggerconstantcontract",
        headers=headers or {},
        json={
            "owner_address": wallet,
            "contract_address": contract,
            "function_selector": "balanceOf(address)",
            "parameter": parameter,
            "visible": True,
        },
        timeout=12,
    )
    response.raise_for_status()
    body = response.json() or {}
    raw = ((body.get("constant_result") or [None])[0]) or ""
    if not raw:
        raise ValueError("empty balanceOf result")
    return money(Decimal(int(str(raw), 16)) / Decimal("1000000"))


def fetch_platform_wallet_usdt(address=None) -> tuple[Decimal, str]:
    """USDT TRC-20 через TronGrid. 429 → last-known-good / manual pin, не обнуляем."""
    import time

    from django.conf import settings

    wallet = (address or getattr(settings, "CASH_REGISTER_TRC20_WALLET", "") or "").strip()
    if not wallet:
        return ZERO, ""

    manual = _manual_wallet_balances()
    if wallet in manual:
        _remember_wallet(wallet, manual[wallet])
        return manual[wallet], wallet

    recalled = _recall_wallet(wallet)
    cached_pair = _WALLET_CACHE.get(wallet)
    if (
        cached_pair is not None
        and (time.monotonic() - cached_pair[1]) < _WALLET_CACHE_TTL_SEC
    ):
        return cached_pair[0], wallet

    contract = (getattr(settings, "USDT_TRC20_CONTRACT", None) or "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t").strip()
    headers = {}
    api_key = (getattr(settings, "TRONGRID_API_KEY", None) or "").strip()
    if api_key:
        headers["TRON-PRO-API-KEY"] = api_key
    try:
        import requests

        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                response = requests.get(
                    f"https://api.trongrid.io/v1/accounts/{wallet}",
                    headers=headers,
                    timeout=12,
                )
                if response.status_code == 429:
                    time.sleep(2.0 * (attempt + 1))
                    last_exc = requests.exceptions.HTTPError(
                        "429 Too Many Requests", response=response
                    )
                    continue
                response.raise_for_status()
                rows = (response.json() or {}).get("data") or []
                account = rows[0] if rows else {}
                for item in account.get("trc20") or []:
                    if not isinstance(item, dict):
                        continue
                    raw = item.get(contract)
                    if raw is None:
                        continue
                    amount = money(Decimal(str(raw)) / Decimal("1000000"))
                    _remember_wallet(wallet, amount)
                    return amount, wallet
                # Пустой data бывает у адреса, который получил только USDT и ещё не активирован TRX.
                # /v1/accounts тогда не показывает 722 USDT, а balanceOf показывает.
                amount = fetch_trc20_balance_of(wallet, contract, headers)
                _remember_wallet(wallet, amount)
                return amount, wallet
            except Exception as exc:
                last_exc = exc
                time.sleep(0.8 * (attempt + 1))
        if last_exc is not None:
            logger.warning("cash register wallet fetch failed for %s: %s", wallet, last_exc)
    except Exception:
        logger.warning("cash register wallet fetch failed for %s", wallet, exc_info=True)

    if recalled is not None:
        logger.warning(
            "cash register wallet %s using last-known-good %s after fetch failure",
            wallet,
            recalled,
        )
        return recalled, wallet
    return ZERO, wallet


def cash_register_include_trader_wallets() -> bool:
    from django.conf import settings

    raw = getattr(settings, "CASH_REGISTER_INCLUDE_TRADER_WALLETS", "1")
    return str(raw).strip().lower() not in {"0", "false", "no", "off"}


def iter_cash_wallet_targets(trader_team_ids=None) -> list[tuple[str, str]]:
    """Адреса для on-chain USDT в кассе: платформенный + watched кошельки трейдеров.

    trader_team_ids задан — только кошельки этих команд, без общего платформенного.
    """
    from django.conf import settings

    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    own_wallets = trader_team_ids is not None

    def _add(address: str, label: str) -> None:
        addr = (address or "").strip()
        if not addr or addr in seen:
            return
        seen.add(addr)
        out.append((addr, label))

    if not own_wallets:
        platform = (getattr(settings, "CASH_REGISTER_TRC20_WALLET", "") or "").strip()
        _add(platform, "platform_wallet")

        extra = (getattr(settings, "CASH_REGISTER_EXTRA_WALLETS", "") or "").strip()
        for part in extra.split(","):
            _add(part, "owner_wallet")

    if cash_register_include_trader_wallets():
        try:
            from trade.models import WatchedDepositWallet

            qs = (
                WatchedDepositWallet.objects.filter(enabled=True)
                .select_related("trader__user")
                .order_by("address_public")
            )
            if own_wallets:
                qs = qs.filter(trader__team_id__in=list(trader_team_ids))
            for w in qs:
                uname = w.trader.user.username if w.trader_id and w.trader.user_id else "?"
                _add(w.address_public, f"trader:{uname}")
        except Exception:
            logger.warning("cash register: cannot list watched trader wallets", exc_info=True)
    return out


def _split_addresses(raw: str) -> list[str]:
    out = []
    seen = set()
    for part in (raw or "").split(","):
        addr = part.strip()
        if addr and addr not in seen:
            seen.add(addr)
            out.append(addr)
    return out


def partner_wallet_addresses() -> list[str]:
    from django.conf import settings

    raw = (getattr(settings, "CASH_REGISTER_PARTNER_WALLETS", None) or "TTUdWbvNYUzYxZKa6WPBobxsMBZCG9QgRV").strip()
    return _split_addresses(raw)


def partner2_wallet_addresses() -> list[str]:
    from django.conf import settings

    raw = (getattr(settings, "CASH_REGISTER_PARTNER2_WALLETS", None) or "TPFkg7Vbjhj9mwCJJ2D6pEUwma21F4TxmP").strip()
    return _split_addresses(raw)


def first_partner_usernames() -> set[str]:
    from django.conf import settings

    raw = (getattr(settings, "CASH_REGISTER_PARTNER_USERNAMES", None) or "smart,smart_admin").strip()
    return {part.strip().lower() for part in raw.split(",") if part.strip()}


def partner_cash_is_second(username: str | None) -> bool:
    """Второй кабинет: не smart/smart_admin. Пустой логин оставляет прежнюю кассу Smart."""
    name = (username or "").strip().lower()
    if not name or name in first_partner_usernames():
        return False
    from django.conf import settings

    pinned = (getattr(settings, "CASH_REGISTER_PARTNER2_USERNAME", None) or "").strip().lower()
    if pinned:
        return name == pinned
    return True


def partner_cash_wallet_addresses(username: str | None = None) -> list[str]:
    if partner_cash_is_second(username):
        blocked = set(partner_wallet_addresses())
        return [addr for addr in partner2_wallet_addresses() if addr not in blocked]
    return partner_wallet_addresses()


def fetch_cash_wallets_usdt(
    trader_team_ids=None,
    *,
    include_partner_wallets=False,
    partner_wallets=None,
    exclude_wallets=None,
) -> tuple[Decimal, list[dict]]:
    """Сумма USDT TRC-20: платформа + кошельки трейдеров (как ты считаешь в TronLink)."""
    import time

    rows: list[dict] = []
    total = ZERO
    blocked = {addr for addr in (exclude_wallets or []) if addr}
    targets = [
        (address, label)
        for address, label in iter_cash_wallet_targets(trader_team_ids=trader_team_ids)
        if address not in blocked
    ]
    if include_partner_wallets:
        seen = {address for address, _label in targets}
        addresses = partner_wallet_addresses() if partner_wallets is None else list(partner_wallets)
        for address in addresses:
            if address and address not in seen and address not in blocked:
                seen.add(address)
                targets.append((address, "partner_wallet"))
    for i, (address, label) in enumerate(targets):
        if i:
            # TronGrid free tier легко ловит 429 на втором адресе
            time.sleep(2.0)
        amount, _ = fetch_platform_wallet_usdt(address)
        total = money(total + amount)
        rows.append({
            "username": label,
            "address": address,
            "available": money_str(amount),
            "kind": "trc20_usdt",
        })
    return total, rows


def fx_spread(usd_amount, psp_usd_amount) -> Decimal:
    merchant_usd = money(usd_amount)
    psp_usd = money(psp_usd_amount)
    if psp_usd <= 0:
        psp_usd = merchant_usd
    return money(psp_usd - merchant_usd)


def payin_pnl(*, merchant_fee, trader_fee, agent_fee, usd_amount, psp_usd_amount) -> Decimal:
    return money(
        money(merchant_fee)
        + fx_spread(usd_amount, psp_usd_amount)
        - money(trader_fee)
        - money(agent_fee)
    )


def payout_pnl(*, merchant_fee, trader_fee) -> Decimal:
    return money(money(merchant_fee) - money(trader_fee))


def merchant_fee_to_usd(merchant_fee, amount, usd_amount, *, fiat_settlement: bool) -> Decimal:
    """Melbet fiat settlement stores merchant_fee in KZT/KGS; convert to USDT for PnL."""
    fee = money(merchant_fee)
    if not fiat_settlement:
        return fee
    amt = money(amount)
    usd = money(usd_amount)
    if amt <= 0 or usd <= 0:
        return ZERO
    return money(fee * usd / amt)


def moscow_bounds(now=None):
    current = (now or timezone.now()).astimezone(MSK)
    day_start = current.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return current, day_start, month_start


def _psp_effective_usd():
    return Case(
        When(psp_usd_amount__gt=0, then=F("psp_usd_amount")),
        default=F("usd_amount"),
        output_field=DEC,
    )


def melbet_fiat_merchant_fee_usd_expr():
    """SQL: Melbet KZT/KGS merchant_fee → USDT via fee * usd_amount / amount; else fee as-is.

    Matches by PS name, currency symbol, or safety heuristic (fee > usd_amount —
    USDT MDR cannot exceed deal USD at normal rates).
    """
    from merchant.kzt_settlement import (
        melbet_kgs_ps_names,
        melbet_kzt_ps_names,
        melbet_kzt_usernames,
    )

    melbet_names = sorted(melbet_kzt_usernames()) or ["melbet", "melbet_test"]
    fiat_ps = sorted(
        {
            *(n.upper() for n in melbet_kzt_ps_names()),
            *(n.upper() for n in melbet_kgs_ps_names()),
        }
    ) or ["C2CKZT", "PHONEKZT", "QRKGS", "C2CKGS", "PHONEKGS"]
    fiat_fee_usd = ExpressionWrapper(
        F("merchant_fee") * F("usd_amount") / F("amount"),
        output_field=DEC,
    )
    melbet = {"solution__merchant__user__username__in": melbet_names}
    positive = {"amount__gt": 0, "usd_amount__gt": 0}
    return Case(
        When(
            **melbet,
            solution__payment_system__name__in=fiat_ps,
            **positive,
            then=fiat_fee_usd,
        ),
        When(
            **melbet,
            solution__payment_system__currency__symbol__in=["KZT", "KGS"],
            **positive,
            then=fiat_fee_usd,
        ),
        When(
            **melbet,
            merchant_fee__gt=F("usd_amount"),
            **positive,
            then=fiat_fee_usd,
        ),
        default=F("merchant_fee"),
        output_field=DEC,
    )


def melbet_fiat_trader_fee_usd_expr():
    """SQL: Melbet out trader_fee иногда в KZT/KGS (create), иногда уже USDT (recalculate).

    Heuristic: fee > usd_amount → фиат, конвертим fee*usd/amount; иначе уже USDT.
    Без этого тестовая PHONEKGS 5000 / fee 125 роняла «день» кассы на ~−123 USDT.
    """
    fiat_fee_usd = ExpressionWrapper(
        F("trader_fee") * F("usd_amount") / F("amount"),
        output_field=DEC,
    )
    return Case(
        When(
            trader_fee__gt=F("usd_amount"),
            amount__gt=0,
            usd_amount__gt=0,
            then=fiat_fee_usd,
        ),
        default=F("trader_fee"),
        output_field=DEC,
    )


# Back-compat alias for older shells.
_melbet_fiat_merchant_fee_usd_expr = melbet_fiat_merchant_fee_usd_expr

_PREPAID_RATE_RE = re.compile(r"USDT\s*@\s*([0-9]+(?:[.,][0-9]+)?)", re.I)


def melbet_funding_gap(start: datetime, end: datetime) -> Decimal:
    """На сколько NET завышен: съеденные KZT Melbet оценены по курсу заявки (xe+5),
    а куплены по курсу залива из «Manual crypto prepaid … USDT @ rate».

    Дыра = credit_kzt/курс_залива − credit_kzt/курс_заявки. В отчёте её вычитаем.
    """
    from trade.models import InOrder, Transaction

    lots: list[tuple[datetime, Decimal]] = []
    for tx in (
        Transaction.objects.filter(comment__icontains="USDT @")
        .order_by("creation_date")
        .only("creation_date", "comment")
    ):
        match = _PREPAID_RATE_RE.search(tx.comment or "")
        if not match:
            continue
        rate = Decimal(match.group(1).replace(",", "."))
        if rate > 0:
            lots.append((tx.creation_date, rate))
    if not lots:
        return ZERO

    from merchant.kzt_settlement import melbet_kzt_usernames

    names = list(melbet_kzt_usernames()) or ["melbet"]
    gap = ZERO
    orders = (
        InOrder.objects.filter(
            status__name="Completed",
            completion_date__gte=start,
            completion_date__lt=end,
            solution__merchant__user__username__in=names,
            amount__gt=0,
            usd_amount__gt=0,
            merchant_fee__gt=F("usd_amount"),
        )
        .only(
            "amount",
            "usd_amount",
            "merchant_fee",
            "merchant_rate",
            "completion_date",
        )
        .order_by("completion_date")
    )
    lot_i = 0
    current_rate: Decimal | None = None
    for order in orders.iterator(chunk_size=300):
        when = order.completion_date
        while lot_i < len(lots) and lots[lot_i][0] <= when:
            current_rate = lots[lot_i][1]
            lot_i += 1
        if current_rate is None or current_rate <= 0:
            continue
        amount = Decimal(str(order.amount))
        usd = Decimal(str(order.usd_amount))
        fee = Decimal(str(order.merchant_fee))
        order_rate = Decimal(str(order.merchant_rate or 0))
        if order_rate <= 0 and usd > 0:
            order_rate = amount / usd
        if order_rate <= 0:
            continue
        credit = amount - fee
        if credit <= 0:
            continue
        gap += credit / current_rate - credit / order_rate
    return money(gap)


def _period_pnl(start: datetime, end: datetime, merchant_ids=None, team_ids=None) -> dict:
    from basics.models import PlatformExpense
    from trade.models import InOrder, OutOrder

    mdr_usd = melbet_fiat_merchant_fee_usd_expr()
    trader_fee_usd = melbet_fiat_trader_fee_usd_expr()
    in_qs = InOrder.objects.filter(
        status__name="Completed",
        completion_date__gte=start,
        completion_date__lt=end,
    )
    out_qs = OutOrder.objects.filter(
        status__name="Completed",
        completion_date__gte=start,
        completion_date__lt=end,
    )
    scoped = merchant_ids is not None or team_ids is not None
    if scoped:
        pool = Q()
        has_pool = False
        if merchant_ids:
            pool |= Q(solution__merchant_id__in=list(merchant_ids))
            has_pool = True
        if team_ids:
            pool |= Q(payment_details__group__trader__team_id__in=list(team_ids))
            has_pool = True
        in_qs = in_qs.filter(pool) if has_pool else in_qs.none()
        out_qs = out_qs.filter(pool) if has_pool else out_qs.none()
    in_agg = in_qs.aggregate(
        merchant_fee=Coalesce(Sum(mdr_usd), Value(ZERO, output_field=DEC)),
        trader_fee=Coalesce(Sum(trader_fee_usd), Value(ZERO, output_field=DEC)),
        agent_fee=Coalesce(Sum("agent_fee"), Value(ZERO, output_field=DEC)),
        fx_spread=Coalesce(
            Sum(ExpressionWrapper(_psp_effective_usd() - F("usd_amount"), output_field=DEC)),
            Value(ZERO, output_field=DEC),
        ),
        turnover=Coalesce(Sum("usd_amount"), Value(ZERO, output_field=DEC)),
        count=Count("id"),
    )
    out_agg = out_qs.aggregate(
        merchant_fee=Coalesce(Sum(mdr_usd), Value(ZERO, output_field=DEC)),
        trader_fee=Coalesce(Sum(trader_fee_usd), Value(ZERO, output_field=DEC)),
        turnover=Coalesce(Sum("usd_amount"), Value(ZERO, output_field=DEC)),
        count=Count("id"),
    )
    if scoped:
        expenses = {"total": ZERO, "count": 0}
    else:
        expenses = PlatformExpense.objects.filter(created_at__gte=start, created_at__lt=end).aggregate(
            total=Coalesce(Sum("amount"), Value(ZERO, output_field=DEC)),
            count=Count("id"),
        )
    payin_mdr = money(in_agg["merchant_fee"])
    payin_fx = money(in_agg["fx_spread"])
    payin_trader = money(in_agg["trader_fee"])
    agent = money(in_agg["agent_fee"])
    payout_mdr = money(out_agg["merchant_fee"])
    payout_trader = money(out_agg["trader_fee"])
    expense_total = money(expenses["total"])
    rate_gap = ZERO if scoped else melbet_funding_gap(start, end)
    net = money(
        payin_mdr
        + payin_fx
        + payout_mdr
        - payin_trader
        - payout_trader
        - agent
        - expense_total
        - rate_gap
    )
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "orders_in": in_agg["count"],
        "orders_out": out_agg["count"],
        "turnover_in": money_str(in_agg["turnover"]),
        "turnover_out": money_str(out_agg["turnover"]),
        "payin_mdr": money_str(payin_mdr),
        "payin_fx": money_str(payin_fx),
        "payout_mdr": money_str(payout_mdr),
        "trader_fee": money_str(payin_trader + payout_trader),
        "agent_fee": money_str(agent),
        "expenses": money_str(expense_total),
        "expense_count": expenses["count"],
        "melbet_rate_gap": money_str(rate_gap),
        "net": money_str(net),
    }


def partner_investment_rows(raw: str | None = None) -> list[dict]:
    """Начальные вложения партнёров. Вычитаются из итоговой кассы."""
    from django.conf import settings

    if raw is None:
        raw = (getattr(settings, "CASH_REGISTER_PARTNER_INVESTMENTS", None) or "partner55:1000,partner77:500").strip()
    else:
        raw = (raw or "").strip()
    rows = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        name, _, amount = part.partition(":")
        name = name.strip()
        if not name:
            continue
        amount = amount.strip()
        shown = ""
        if amount:
            try:
                shown = money_str(amount)
            except Exception:
                shown = amount
        rows.append({
            "username": name,
            "available": shown,
            "included_in_cash": True,
            "note": "initial_investment",
        })
    return rows


def _partner_merchant_net(merchant, *, kzt_rate) -> Decimal:
    net = money(_bal(merchant, "balance") + _bal(merchant, "frozen_balance"))
    kzt = money(_bal(merchant, "balance_kzt") + _bal(merchant, "frozen_balance_kzt"))
    if kzt:
        net = money(net + kzt_to_usd(kzt, rate=kzt_rate))
    kgs = money(_bal(merchant, "balance_kgs") + _bal(merchant, "frozen_balance_kgs"))
    if kgs:
        from basics.models import PaymentSystem

        ps = PaymentSystem.objects.filter(name="PHONEKGS").only("usdt_exchange_rate").first()
        rate = money(getattr(ps, "usdt_exchange_rate", 0) if ps is not None else 0)
        if rate > 0:
            net = money(net + kgs / rate)
    return net


def partner_snapshot(now=None, team_ids=None, merchant_ids=None, partner_username=None) -> dict:
    """Касса партнёр-админа.

    Активы: кошельки пула, плюс трейдеры/провайдеры с отрицательным балансом,
    плюс мерчанты с отрицательным балансом (сумма со знаком плюс).
    Долги: мерчанты с положительным балансом и трейдеры/провайдеры с положительным.
    У мерчанта net = баланс − rolling reserve. Отрицательный net — мерчант нам должен, это актив.
    Касса = активы − долги − вложения этого кабинета.
    smart / smart_admin читают свой кошелёк и свои вложения.
    Второй кабинет читает TPFkg7Vbjhj9mwCJJ2D6pEUwma21F4TxmP и отдельные вложения.
    """
    from basics.models import Trader
    from merchant.models import Merchant

    current, day_start, month_start = moscow_bounds(now)
    kzt_rate = c2ckzt_usdt_rate()
    team_ids = list(team_ids or [])
    merchant_ids = list(merchant_ids or [])

    second_cabinet = partner_cash_is_second(partner_username)
    wallet_usdt, wallet_rows = fetch_cash_wallets_usdt(
        trader_team_ids=team_ids,
        include_partner_wallets=True,
        partner_wallets=partner_cash_wallet_addresses(partner_username),
        exclude_wallets=partner_wallet_addresses() if second_cabinet else None,
    )
    if second_cabinet:
        from django.conf import settings

        investments = partner_investment_rows(getattr(settings, "CASH_REGISTER_PARTNER2_INVESTMENTS", "") or "")
    else:
        investments = partner_investment_rows()

    trader_asset_rows = []
    trader_debt_rows = []
    trader_asset_total = ZERO
    trader_debt_total = ZERO
    traders = Trader.objects.select_related("user", "balance_usdt", "frozen_balance_usdt", "team")
    if team_ids:
        traders = traders.filter(team_id__in=team_ids)
    else:
        traders = traders.none()
    for trader in traders:
        available = _bal(trader, "balance_usdt")
        frozen = _bal(trader, "frozen_balance_usdt")
        net = money(available + frozen)
        if net == 0:
            continue
        username = trader.user.username if trader.user_id else ""
        row = {
            "username": username,
            "available": money_str(available),
            "frozen": money_str(frozen),
            "net": money_str(abs(net)),
            "team": trader.team.name if trader.team_id else "",
        }
        if net < 0:
            owed = money(-net)
            trader_asset_total += owed
            row["net"] = money_str(owed)
            row["note"] = "trader_owes_us"
            trader_asset_rows.append(row)
        else:
            trader_debt_total += net
            row["net"] = money_str(net)
            trader_debt_rows.append(row)

    merchant_asset_rows = []
    merchant_debt_rows = []
    merchant_asset_total = ZERO
    merchant_debt_total = ZERO
    merchants = Merchant.objects.select_related(
        "user",
        "balance",
        "frozen_balance",
        "balance_kzt",
        "frozen_balance_kzt",
        "balance_kgs",
        "frozen_balance_kgs",
    )
    if merchant_ids:
        merchants = merchants.filter(id__in=merchant_ids)
    else:
        merchants = merchants.none()
    for merchant in merchants:
        balance = _partner_merchant_net(merchant, kzt_rate=kzt_rate)
        rolling = money(merchant.rolling_reserve)
        net = money(balance - rolling)
        if net == 0:
            continue
        username = merchant.user.username if merchant.user_id else ""
        shown = money(abs(net))
        row = {
            "username": username,
            "available": money_str(_bal(merchant, "balance")),
            "frozen": money_str(_bal(merchant, "frozen_balance")),
            "rolling_reserve": money_str(rolling),
            "net": money_str(shown),
            "merchant_available": money_str(balance),
            "kind": "partner_merchant",
        }
        if net < 0:
            merchant_asset_total += shown
            row["available"] = money_str(shown)
            row["note"] = "merchant_owes_us"
            merchant_asset_rows.append(row)
        else:
            merchant_debt_total += shown
            row["net"] = money_str(net)
            merchant_debt_rows.append(row)

    investments_total = ZERO
    for row in investments:
        if row.get("available"):
            investments_total += money(row["available"])
    investments_total = money(investments_total)

    assets_total = money(wallet_usdt + trader_asset_total + merchant_asset_total)
    liabilities_total = money(merchant_debt_total + trader_debt_total)
    cash = money(assets_total - liabilities_total - investments_total)
    return {
        "as_of": current.isoformat(),
        "timezone": "Europe/Moscow",
        "partner_cash": True,
        "cash": money_str(cash),
        "equity": money_str(cash),
        "accounting_margin": "0.00",
        "kzt_usdt_rate": money_str(kzt_rate),
        "assets": {
            "total": money_str(assets_total),
            "psp_total": "0.00",
            "traders_total": money_str(trader_asset_total),
            "receivables_total": money_str(merchant_asset_total),
            "wallet_total": money_str(wallet_usdt),
            "investments_total": money_str(investments_total),
            "psp": [],
            "traders": sorted(trader_asset_rows, key=lambda row: row["username"]),
            "receivables": sorted(merchant_asset_rows, key=lambda row: row["username"]),
            "wallets": wallet_rows,
            "investments": investments,
        },
        "liabilities": {
            "total": money_str(liabilities_total),
            "merchants_total": money_str(merchant_debt_total),
            "agents_total": "0.00",
            "teamleads_total": "0.00",
            "psp_deposits_total": "0.00",
            "traders_owed_total": money_str(trader_debt_total),
            "insurance_deposits_total": "0.00",
            "merchants": sorted(merchant_debt_rows, key=lambda row: row["username"]),
            "agents": [],
            "teamleads": [],
            "psp_deposits": [],
            "traders_owed": sorted(trader_debt_rows, key=lambda row: row["username"]),
        },
        "memo": {
            "rolling_reserve": "0.00",
            "working_deposit": "0.00",
            "platform_aggregator": "0.00",
            "investments_excluded": False,
            "note": (
                "Касса партнёра = кошельки + трейдеры с минусом + мерчанты с минусом после rolling "
                "− мерчанты с плюсом − трейдеры с плюсом − вложения"
                + (
                    " " + ", ".join(row["username"] for row in investments)
                    if investments
                    else ""
                )
                + "."
            ),
        },
        "pnl": {
            "day": _period_pnl(day_start, current, merchant_ids=merchant_ids, team_ids=team_ids),
            "month": _period_pnl(month_start, current, merchant_ids=merchant_ids, team_ids=team_ids),
        },
    }


def snapshot(now=None, team_ids=None, merchant_ids=None, agent_ids=None, teamlead_ids=None, partner_username=None) -> dict:
    from basics.models import TeamLead, Trader
    from merchant.models import Agent, Merchant

    if team_ids is not None or merchant_ids is not None:
        return partner_snapshot(
            now=now,
            team_ids=team_ids,
            merchant_ids=merchant_ids,
            partner_username=partner_username,
        )

    current, day_start, month_start = moscow_bounds(now)
    prepaid_psp = prepaid_to_psp_names()
    deposit_psp = deposit_from_psp_names()
    merchant_names = liability_merchant_names()
    rolling_names = rolling_merchant_names()
    owed_traders = owed_to_trader_names()

    psp_rows = []
    owed_trader_rows = []
    psp_deposit_rows = []
    psp_total = ZERO
    owed_trader_total = ZERO
    deposit_total = ZERO
    insurance_total = ZERO
    psp_deposit_owed_total = ZERO
    seen_insurance_teams: set = set()
    traders = Trader.objects.select_related(
        "user", "balance_usdt", "frozen_balance_usdt", "team"
    )
    if team_ids is not None:
        traders = traders.filter(team_id__in=list(team_ids))
    for trader in traders:
        available = _bal(trader, "balance_usdt")
        frozen = _bal(trader, "frozen_balance_usdt")
        username = trader.user.username if trader.user_id else ""
        insurance = money(getattr(trader.team, "insurance_deposit", 0) or 0) if trader.team_id else ZERO
        row = {
            "username": username,
            "available": money_str(available),
            "frozen": money_str(frozen),
            "credit_limit": money_str(trader.credit_limit),
            "working_deposit": money_str(trader.working_deposit),
            "insurance_deposit": money_str(insurance),
        }
        deposit_total += money(trader.working_deposit)
        if username in prepaid_psp:
            held = psp_held_usdt(available, frozen)
            row["held"] = money_str(held)
            row["deposit_owed"] = "0.00"
            psp_rows.append(row)
            psp_total += held
        elif username in deposit_psp:
            owed = psp_deposit_owed(trader.working_deposit, available)
            row["held"] = "0.00"
            row["deposit_owed"] = money_str(owed)
            if owed > 0:
                psp_deposit_owed_total += owed
                psp_deposit_rows.append({
                    "username": username,
                    "available": money_str(available),
                    "working_deposit": money_str(trader.working_deposit),
                    "net": money_str(owed),
                    "frozen": "0.00",
                    "rolling_reserve": "0.00",
                    "note": "deposit_from_psp",
                })
        elif username in owed_traders:
            bal_owed = trader_balance_owed(available, frozen)
            team_id = trader.team_id
            team_name = trader.team.name if trader.team_id else ""
            ins_owed = ZERO
            if team_id and team_id not in seen_insurance_teams:
                seen_insurance_teams.add(team_id)
                ins_owed = insurance
                insurance_total += ins_owed
            net = money(bal_owed + ins_owed)
            deposit_wallet = ""
            try:
                from trade.crypto_deposit_watch import deposit_address_for_trader

                deposit_wallet = deposit_address_for_trader(trader) or ""
            except Exception:
                deposit_wallet = ""
            topups_day = ZERO
            topups_month = ZERO
            try:
                from trade.models import CryptoDepositCredit, WatchedDepositWallet

                wqs = WatchedDepositWallet.objects.filter(trader_id=trader.id, enabled=True)
                credits = CryptoDepositCredit.objects.filter(wallet__in=wqs, credited=True)
                topups_day = money(
                    credits.filter(created_at__gte=day_start).aggregate(s=Sum("amount"))["s"] or 0
                )
                topups_month = money(
                    credits.filter(created_at__gte=month_start).aggregate(s=Sum("amount"))["s"] or 0
                )
            except Exception:
                pass
            row["team"] = team_name
            row["balance_owed"] = money_str(bal_owed)
            row["insurance_owed"] = money_str(ins_owed)
            row["net"] = money_str(net)
            row["deposit_wallet"] = deposit_wallet
            row["topups_day"] = money_str(topups_day)
            row["topups_month"] = money_str(topups_month)
            row["note"] = "owed_to_trader"
            if net > 0:
                owed_trader_total += net
                owed_trader_rows.append(row)
        # остальные трейдеры/PSP в кассу не входят

    from merchant.kzt_settlement import is_melbet_merchant

    merchant_rows = []
    receivable_rows = []
    merchant_total = ZERO
    receivable_total = ZERO
    rolling_total = ZERO
    kzt_rate = c2ckzt_usdt_rate()
    merchants = Merchant.objects.select_related(
        "user",
        "balance",
        "frozen_balance",
        "balance_kzt",
        "frozen_balance_kzt",
        "balance_kgs",
        "frozen_balance_kgs",
    )
    if merchant_ids is not None:
        merchants = merchants.filter(id__in=list(merchant_ids))
    for merchant in merchants:
        available = _bal(merchant, "balance")
        frozen = _bal(merchant, "frozen_balance")
        rolling = money(merchant.rolling_reserve)
        rolling_total += rolling
        username = merchant.user.username if merchant.user_id else ""
        if is_melbet_merchant(merchant) and not username.endswith("_test"):
            kzt = money(_bal(merchant, "balance_kzt") + _bal(merchant, "frozen_balance_kzt"))
            kgs = money(_bal(merchant, "balance_kgs") + _bal(merchant, "frozen_balance_kgs"))
            kzt_usd = kzt_to_usd(kzt, rate=kzt_rate)
            if kzt_usd < 0:
                owed = money(-kzt_usd)
                receivable_total += owed
                receivable_rows.append({
                    "username": username,
                    "kind": "melbet_kzt",
                    "kzt": money_str(kzt),
                    "kgs": money_str(kgs),
                    "rate": money_str(kzt_rate),
                    "available": money_str(owed),
                    "frozen": money_str(_bal(merchant, "frozen_balance_kzt")),
                    "rolling_reserve": "0.00",
                    "net": money_str(owed),
                    "note": "melbet_owes_us",
                })
            continue
        if username in rolling_names:
            # net = available+frozen − rolling
            # >0 → мы должны мерчу (пассив); <0 → мерч держит наш rolling (актив)
            net = merchant_usdt_net(available, frozen, rolling)
            if net > 0:
                merchant_total += net
                merchant_rows.append({
                    "username": username,
                    "available": money_str(available),
                    "frozen": money_str(frozen),
                    "rolling_reserve": money_str(rolling),
                    "net": money_str(net),
                    "note": "mostbet_we_owe",
                })
            elif net < 0:
                held = money(-net)
                receivable_total += held
                receivable_rows.append({
                    "username": username,
                    "kind": "mostbet_rolling",
                    "available": money_str(held),
                    "frozen": money_str(frozen),
                    "rolling_reserve": money_str(rolling),
                    "merchant_available": money_str(available),
                    "net": money_str(held),
                    "note": "mostbet_holds_our_rolling",
                })
            continue
        if username not in merchant_names:
            continue
        net = money(available + frozen)
        if net <= 0:
            continue
        merchant_total += net
        merchant_rows.append({
            "username": username,
            "available": money_str(available),
            "frozen": money_str(frozen),
            "rolling_reserve": money_str(rolling),
            "net": money_str(net),
        })

    agent_rows = []
    agent_total = ZERO
    agents = Agent.objects.select_related("user", "balance", "frozen_balance")
    if agent_ids is not None:
        agents = agents.filter(id__in=list(agent_ids))
    for agent in agents:
        available = _bal(agent, "balance")
        frozen = _bal(agent, "frozen_balance")
        agent_total += money(available + frozen)
        agent_rows.append({
            "username": agent.user.username if agent.user_id else "",
            "available": money_str(available),
            "frozen": money_str(frozen),
        })

    teamlead_rows = []
    teamlead_total = ZERO
    teamleads = TeamLead.objects.select_related("user", "balance", "frozen_balance")
    if teamlead_ids is not None:
        teamleads = teamleads.filter(id__in=list(teamlead_ids))
    for teamlead in teamleads:
        available = _bal(teamlead, "balance")
        frozen = _bal(teamlead, "frozen_balance")
        teamlead_total += money(available + frozen)
        teamlead_rows.append({
            "username": teamlead.user.username if teamlead.user_id else "",
            "available": money_str(available),
            "frozen": money_str(frozen),
        })

    # On-chain USDT: платформенный кошелёк + WatchedDepositWallet трейдеров
    # (физическая ликвидность; долг трейдеру по ЛК уже в liabilities.traders_owed).
    own_wallets = team_ids is not None or merchant_ids is not None
    wallet_usdt, wallet_rows = fetch_cash_wallets_usdt(
        trader_team_ids=team_ids if own_wallets else None
    )

    # Маржа сделок физически оседает на Balance type=2 (агрегатор) — в A−L не входит,
    # иначе двойной счёт с пассивами. Показываем в memo для сверки с дневным NET.
    # У партнёра это общий кошелёк площадки, в его кассу он не входит.
    from basics.models import Balance as BalanceModel

    if own_wallets:
        aggregator_total = ZERO
    else:
        aggregator_total = money(
            BalanceModel.objects.filter(type=2).aggregate(s=Sum("amount"))["s"] or 0
        )

    # trader_total — пассив (долг живым трейдерам), не актив
    assets_total = money(psp_total + receivable_total + wallet_usdt)
    liabilities_total = money(
        merchant_total + agent_total + teamlead_total + psp_deposit_owed_total + owed_trader_total
    )
    cash = money(assets_total - liabilities_total)
    # accounting_margin = Balance type=2. Это НЕ выводимый USDT на TronLink/PSP.
    # Реальные деньги владельца ≈ cash (A−L ликвидности), не cash+aggregator.
    accounting_margin = aggregator_total
    end = current
    return {
        "as_of": current.isoformat(),
        "timezone": "Europe/Moscow",
        "cash": money_str(cash),
        # back-compat for UI that still reads equity; same as cash (real liquidity gap)
        "equity": money_str(cash),
        "accounting_margin": money_str(accounting_margin),
        "kzt_usdt_rate": money_str(kzt_rate),
        "assets": {
            "total": money_str(assets_total),
            "psp_total": money_str(psp_total),
            "traders_total": "0.00",
            "receivables_total": money_str(receivable_total),
            "wallet_total": money_str(wallet_usdt),
            "psp": sorted(psp_rows, key=lambda row: row["username"]),
            "traders": [],
            "receivables": sorted(receivable_rows, key=lambda row: row["username"]),
            "wallets": wallet_rows,
        },
        "liabilities": {
            "total": money_str(liabilities_total),
            "merchants_total": money_str(merchant_total),
            "agents_total": money_str(agent_total),
            "teamleads_total": money_str(teamlead_total),
            "psp_deposits_total": money_str(psp_deposit_owed_total),
            "traders_owed_total": money_str(owed_trader_total),
            "insurance_deposits_total": money_str(insurance_total),
            "merchants": sorted(merchant_rows, key=lambda row: row["username"]),
            "agents": sorted(agent_rows, key=lambda row: row["username"]),
            "teamleads": sorted(teamlead_rows, key=lambda row: row["username"]),
            "psp_deposits": sorted(psp_deposit_rows, key=lambda row: row["username"]),
            "traders_owed": sorted(owed_trader_rows, key=lambda row: row["username"]),
        },
        "memo": {
            "rolling_reserve": money_str(rolling_total),
            "working_deposit": money_str(deposit_total),
            "platform_aggregator": money_str(aggregator_total),
            "note": (
                "Касса = реальный разрыв ликвидности (кошельки+PSP+receivable − долги). "
                "Агрегатор (~type=2) — учётная маржа в БД, не Tether на кошельке. "
                "Дневной NET должен в идеале улучшать кассу через рост выводимых остатков / "
                "падение долгов; если касса стоит — маржа съедена ростом пассивов или "
                "сидит в невыводимом Melbet KZT. Mostbet rolling: avail<RR → нам должны."
            ),
        },
        "pnl": {
            "day": _period_pnl(day_start, end, merchant_ids=merchant_ids, team_ids=team_ids),
            "month": _period_pnl(month_start, end, merchant_ids=merchant_ids, team_ids=team_ids),
        },
    }


def format_telegram(data: dict | None = None) -> str:
    data = data or snapshot()
    day = data["pnl"]["day"]
    month = data["pnl"]["month"]
    return (
        f"Касса {data['cash']} USDT ({data['timezone']}) — реальная ликвидность A−L\n"
        f"учётная маржа (агрегатор, НЕ выводимый USDT) "
        f"{data.get('memo', {}).get('platform_aggregator', '0.00')}\n"
        f"активы {data['assets']['total']} − пассивы {data['liabilities']['total']}\n"
        f"PSP предоплата {data['assets']['psp_total']} · "
        f"кошелёк {data['assets'].get('wallet_total', '0.00')} · "
        f"Melbet {data['assets'].get('receivables_total', '0.00')}\n"
        f"мерчи {data['liabilities']['merchants_total']} · "
        f"депозит PSP {data['liabilities'].get('psp_deposits_total', '0.00')} · "
        f"трейдеры {data['liabilities'].get('traders_owed_total', '0.00')} · "
        f"агенты {data['liabilities']['agents_total']} · "
        f"тимлиды {data['liabilities']['teamleads_total']}\n"
        f"день {day['net']} (MDR {day['payin_mdr']}+{day['payout_mdr']} · FX {day['payin_fx']} · "
        f"PSP {day['trader_fee']} · агент {day['agent_fee']} · расход {day['expenses']} · "
        f"Melbet залив {day.get('melbet_rate_gap', '0.00')})\n"
        f"месяц {month['net']}\n"
        f"агрегатор(type2) {data['memo'].get('platform_aggregator', '0.00')} · "
        f"трейдеры-команды {data['liabilities'].get('traders_owed_total', '0.00')}"
    )
