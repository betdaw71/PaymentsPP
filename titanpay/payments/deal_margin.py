"""Маржа площадки на pay-in: не выдавать трейдеру/PSP, если зазор < минимума.

PnL (USDT) = merchant_fee + FX_spread − trader_fee − agent_fee
  FX_spread = psp_usd − merchant_usd
  teamlead_share = merchant_usd × TL% / 100  (% от оборота; режется с трейдера, не доп. расход площадки;
                  в разборе показываем отдельно)

Минимум: DEAL_MARGIN_MIN_PCT % от merchant_usd (дефолт 0.2).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

logger = logging.getLogger(__name__)

TWOPLACES = Decimal("0.01")
PCTPLACES = Decimal("0.0001")
DEFAULT_MIN_PCT = Decimal("0.2")


def _d(raw) -> Decimal:
    return Decimal(str(raw or 0))


def _money(raw) -> Decimal:
    return _d(raw).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def deal_margin_filter_enabled() -> bool:
    from django.conf import settings

    raw = getattr(settings, "DEAL_MARGIN_FILTER_ENABLED", "1")
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def deal_margin_min_pct() -> Decimal:
    from django.conf import settings

    raw = getattr(settings, "DEAL_MARGIN_MIN_PCT", None)
    try:
        return Decimal(str(raw if raw not in (None, "") else DEFAULT_MIN_PCT))
    except Exception:
        return DEFAULT_MIN_PCT


@dataclass(frozen=True)
class DealMarginQuote:
    amount: Decimal
    merchant_usd: Decimal
    psp_usd: Decimal
    merchant_rate: Decimal
    psp_rate: Decimal
    merchant_mdr: Decimal
    trader_mdr: Decimal
    merchant_fee: Decimal
    trader_fee: Decimal
    agent_fee: Decimal
    teamlead_pct: Decimal
    teamlead_share: Decimal
    fx_spread: Decimal
    platform_pnl: Decimal
    platform_pct: Decimal
    min_pct: Decimal
    ok: bool

    def as_skip_reason(self) -> str:
        return (
            f"margin_low pnl={self.platform_pnl} "
            f"pct={self.platform_pct}% < min={self.min_pct}%"
        )


def _resolve_solution(merchant, payment_system, *, amount=None, ftd=None):
    from merchant.models import MerchantSolution

    if merchant is None or payment_system is None:
        return None
    qs = MerchantSolution.objects.filter(
        merchant=merchant,
        payment_system=payment_system,
        status=1,
    ).select_related("merchant__user", "merchant__agent", "payment_system")
    if ftd is not None:
        hit = qs.filter(ftd=bool(ftd)).first()
        if hit is not None:
            return hit
    # Prefer Standard-ish / any active
    return qs.order_by("ftd", "id").first()


def _trader_mdr_in(trader, payment_system, group_payment_system=None) -> Decimal | None:
    from trade.utils import payin_team_rate_or_none

    if trader is None or getattr(trader, "team_id", None) is None or payment_system is None:
        return None
    team = getattr(trader, "team", None)
    if team is None:
        return None
    row = payin_team_rate_or_none(team, payment_system, group_payment_system)
    if row is None:
        return None
    return _d(row.mdr_in)


def _agent_pct(merchant) -> Decimal:
    agent = getattr(merchant, "agent", None) if merchant is not None else None
    if agent is None:
        return Decimal("0")
    return _d(agent.commission_percent)


def _teamlead_pct(trader) -> Decimal:
    team = getattr(trader, "team", None) if trader is not None else None
    if team is None:
        return Decimal("0")
    return _d(getattr(team, "teamlead_percentage", 0) or 0)


def quote_deal_margin(
    *,
    amount,
    payment_system,
    trader,
    merchant=None,
    solution=None,
    ftd=None,
    group_payment_system=None,
    cross_border_currency="",
) -> DealMarginQuote | None:
    """Оценка маржи до выдачи. None = не можем посчитать → не блокируем."""
    from merchant.tiered_mdr import effective_mdr_in
    from payments.dual_fx import quote_dual_fx

    if payment_system is None or trader is None:
        return None
    if solution is None:
        solution = _resolve_solution(merchant, payment_system, amount=amount, ftd=ftd)
    if solution is None:
        return None
    merchant = merchant or getattr(solution, "merchant", None)

    trader_mdr = _trader_mdr_in(trader, payment_system, group_payment_system)
    if trader_mdr is None:
        return None

    amount = _d(amount)
    fx = quote_dual_fx(
        amount=amount,
        payment_system=payment_system,
        trader=trader,
        merchant=merchant,
        solution=solution,
    )
    merchant_mdr = _d(effective_mdr_in(solution, amount, cross_border_currency=cross_border_currency))
    merchant_usd = _money(fx.merchant_usd)
    psp_usd = _money(fx.psp_usd)
    if merchant_usd <= 0:
        return None

    # Сырые доли до округления до 0.01 USDT — на суммах 10–100 KZT
    # merchant_fee/trader_fee оба схлопываются в 0.01 и ложно дают pnl=0.
    raw_merchant_fee = merchant_usd * merchant_mdr / Decimal("100")
    raw_trader_fee = psp_usd * trader_mdr / Decimal("100")
    agent_pct = _agent_pct(merchant)
    raw_agent_fee = merchant_usd * agent_pct / Decimal("100")
    tl_pct = _teamlead_pct(trader)
    raw_teamlead_share = merchant_usd * tl_pct / Decimal("100")
    raw_fx_spread = psp_usd - merchant_usd
    # Площадка платит trader_fee целиком (TL режется уже с трейдера) + agent_fee.
    raw_platform_pnl = raw_merchant_fee + raw_fx_spread - raw_trader_fee - raw_agent_fee
    raw_platform_pct = (raw_platform_pnl * Decimal("100") / merchant_usd).quantize(
        PCTPLACES, rounding=ROUND_HALF_UP
    )
    merchant_fee = _money(raw_merchant_fee)
    trader_fee = _money(raw_trader_fee)
    agent_fee = _money(raw_agent_fee)
    teamlead_share = _money(raw_teamlead_share)
    fx_spread = _money(raw_fx_spread)
    platform_pnl = _money(raw_platform_pnl)
    platform_pct = raw_platform_pct
    min_pct = deal_margin_min_pct()
    return DealMarginQuote(
        amount=amount,
        merchant_usd=merchant_usd,
        psp_usd=psp_usd,
        merchant_rate=fx.merchant_rate,
        psp_rate=fx.psp_rate,
        merchant_mdr=merchant_mdr,
        trader_mdr=trader_mdr,
        merchant_fee=merchant_fee,
        trader_fee=trader_fee,
        agent_fee=agent_fee,
        teamlead_pct=tl_pct,
        teamlead_share=teamlead_share,
        fx_spread=fx_spread,
        platform_pnl=platform_pnl,
        platform_pct=platform_pct,
        min_pct=min_pct,
        ok=platform_pct >= min_pct,
    )


def _merchant_username(merchant) -> str:
    user = getattr(merchant, "user", None) if merchant is not None else None
    return (getattr(user, "username", None) or "").strip().lower()


def sberobmen_ozon_vnd_pipay(merchant, payment_system, trader=None, cross_border_currency="") -> bool:
    """SberObmen Ozon Vietnam is contracted at 10%, below the PiPay shop 11.2%.

    The margin filter would otherwise skip PiPay and issue no Vietnam requisites.
    """
    from payments.pipay_client import is_pipay_trader

    if _merchant_username(merchant) != "sberobmen":
        return False
    ps_name = (getattr(payment_system, "name", None) or "").strip().lower()
    if ps_name != "ozon":
        return False
    if (cross_border_currency or "").strip().upper() != "VND":
        return False
    return trader is not None and is_pipay_trader(trader)


def skip_deal_margin_for(merchant, payment_system, trader=None, cross_border_currency="") -> bool:
    """pipaym C2CKZT работает в 0% — не режем Asterisk по марже площадки."""
    from payments.psp_payin import pipaym_c2ckzt_asterisk_only

    if pipaym_c2ckzt_asterisk_only(merchant, payment_system):
        return True
    return sberobmen_ozon_vnd_pipay(
        merchant,
        payment_system,
        trader=trader,
        cross_border_currency=cross_border_currency,
    )


def trader_margin_ok_for_payin(
    *,
    amount,
    payment_system,
    trader,
    merchant=None,
    solution=None,
    ftd=None,
    group_payment_system=None,
    cross_border_currency="",
) -> tuple[bool, DealMarginQuote | None]:
    """True = можно выдавать. Фильтр выключен / нет данных → True."""
    if not deal_margin_filter_enabled():
        return True, None
    if skip_deal_margin_for(
        merchant,
        payment_system,
        trader=trader,
        cross_border_currency=cross_border_currency,
    ):
        return True, None
    quote = quote_deal_margin(
        amount=amount,
        payment_system=payment_system,
        trader=trader,
        merchant=merchant,
        solution=solution,
        ftd=ftd,
        group_payment_system=group_payment_system,
        cross_border_currency=cross_border_currency,
    )
    if quote is None:
        return True, None
    if not quote.ok:
        try:
            uname = getattr(getattr(trader, "user", None), "username", None)
            mname = getattr(getattr(merchant, "user", None), "username", None)
            logger.info(
                "DEAL_MARGIN_SKIP merchant=%s trader=%s amount=%s pnl=%s pct=%s min=%s "
                "m_fee=%s t_fee=%s agent=%s tl_share=%s fx=%s",
                mname,
                uname,
                amount,
                quote.platform_pnl,
                quote.platform_pct,
                quote.min_pct,
                quote.merchant_fee,
                quote.trader_fee,
                quote.agent_fee,
                quote.teamlead_share,
                quote.fx_spread,
            )
        except Exception:
            pass
        return False, quote
    return True, quote


def margin_ok_for_group(
    group, *, amount, payment_system, merchant=None, ftd=None, cross_border_currency=""
) -> tuple[bool, str | None]:
    trader = getattr(group, "trader", None)
    ok, quote = trader_margin_ok_for_payin(
        amount=amount,
        payment_system=payment_system,
        trader=trader,
        merchant=merchant,
        ftd=ftd,
        group_payment_system=getattr(group, "payment_system", None),
        cross_border_currency=cross_border_currency,
    )
    if ok:
        return True, None
    return False, quote.as_skip_reason() if quote else "margin_low"
