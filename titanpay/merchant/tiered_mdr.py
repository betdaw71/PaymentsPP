"""Amount-based pay-in MDR for merchants that use tiered rates."""
from __future__ import annotations

from decimal import Decimal
from typing import Sequence

from merchant.kzt_settlement import merchant_fee_in_kzt, uses_melbet_fiat_settlement

# (min_inclusive, max_exclusive, mdr_percent) in order currency (RUB).
Tier = tuple[Decimal, Decimal, Decimal]

NSPAY_MDR_TIERS: Sequence[Tier] = (
    (Decimal("5000"), Decimal("10000"), Decimal("11")),
    (Decimal("10000"), Decimal("999999999"), Decimal("10.5")),
)

TIERED_MERCHANT_MDR: dict[str, Sequence[Tier]] = {
    "nspay": NSPAY_MDR_TIERS,
}


def order_cross_border(order) -> str:
    if order is None:
        return ""
    pay_in = None
    related = getattr(order, "pay_in", None)
    if related is not None and hasattr(related, "order_by"):
        pay_in = related.order_by("-created_at").first()
    return (getattr(pay_in, "cross_border_currency", "") or "").strip().upper()


def geo_mdr_in(solution, cross_border_currency: str = "") -> Decimal | None:
    geo = (cross_border_currency or "").strip().upper()
    if not geo or solution is None or not getattr(solution, "merchant_id", None):
        return None
    payment_system_id = getattr(solution, "payment_system_id", None)
    if not payment_system_id:
        return None
    from merchant.models import MerchantGeoMdr

    row = (
        MerchantGeoMdr.objects.filter(
            merchant_id=solution.merchant_id,
            payment_system_id=payment_system_id,
            cross_border_currency=geo,
        )
        .only("mdr_in")
        .first()
    )
    if row is None:
        return None
    return Decimal(str(row.mdr_in))


def effective_mdr_in(solution, amount, cross_border_currency: str = "") -> Decimal:
    geo_rate = geo_mdr_in(solution, cross_border_currency)
    if geo_rate is not None:
        return geo_rate
    username = getattr(getattr(solution.merchant, "user", None), "username", "") or ""
    tiers = TIERED_MERCHANT_MDR.get(username)
    if not tiers:
        return solution.mdr_in
    amt = Decimal(str(amount))
    for lo, hi, mdr in tiers:
        if lo <= amt < hi:
            return mdr
    return solution.mdr_in


def merchant_payin_fee(
    *,
    solution,
    amount: Decimal,
    usd_amount: Decimal,
    cross_border_currency: str = "",
) -> Decimal:
    mdr = effective_mdr_in(solution, amount, cross_border_currency=cross_border_currency)
    if uses_melbet_fiat_settlement(solution.merchant, solution.payment_system):
        return merchant_fee_in_kzt(amount, mdr)
    return mdr * usd_amount / Decimal(100)
