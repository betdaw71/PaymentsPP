from __future__ import annotations

import re
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP

RUB_QUANT = Decimal("0.01")


def parse_amount(text: str) -> Decimal | None:
    cleaned = text.replace(" ", "").replace("\u00a0", "").replace(",", ".").strip()
    if not re.fullmatch(r"\d+(\.\d+)?", cleaned):
        return None
    value = Decimal(cleaned)
    if value <= 0:
        return None
    return value


def format_rub(amount: Decimal) -> str:
    quantized = amount.quantize(RUB_QUANT, rounding=ROUND_HALF_UP)
    if quantized == quantized.to_integral():
        return str(quantized.to_integral())
    return f"{quantized:.2f}"


def format_crypto(amount: Decimal, precision: int) -> str:
    quantum = Decimal(10) ** -precision
    quantized = amount.quantize(quantum, rounding=ROUND_DOWN)
    text = f"{quantized:.{precision}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def crypto_bounds(rub_min: Decimal, rub_max: Decimal, rate: Decimal, precision: int) -> tuple[Decimal, Decimal]:
    quantum = Decimal(10) ** -precision
    low = (rub_min / rate).quantize(quantum, rounding=ROUND_UP)
    high = (rub_max / rate).quantize(quantum, rounding=ROUND_DOWN)
    if high < low:
        high = low
    return low, high


def quote_buy(rate: Decimal, kind: str, amount: Decimal, precision: int) -> tuple[Decimal, Decimal]:
    quantum = Decimal(10) ** -precision
    if kind == "rub":
        pay = amount.quantize(RUB_QUANT, rounding=ROUND_HALF_UP)
        crypto = (pay / rate).quantize(quantum, rounding=ROUND_DOWN)
    elif kind == "crypto":
        crypto = amount.quantize(quantum, rounding=ROUND_DOWN)
        pay = (crypto * rate).quantize(RUB_QUANT, rounding=ROUND_HALF_UP)
    else:
        raise ValueError(f"unknown amount kind: {kind}")
    if crypto <= 0 or pay <= 0:
        raise ValueError("amount rounds to zero")
    return crypto, pay


def included_commission(gross: Decimal, percent: Decimal) -> Decimal:
    if percent <= 0 or gross <= 0:
        return Decimal("0.00")
    return (gross * percent / (Decimal(100) + percent)).quantize(RUB_QUANT, rounding=ROUND_HALF_UP)


def percent_of(amount: Decimal, percent: Decimal) -> Decimal:
    if percent <= 0 or amount <= 0:
        return Decimal("0.00")
    return (amount * percent / Decimal(100)).quantize(RUB_QUANT, rounding=ROUND_HALF_UP)
