from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Coin:
    code: str
    network: str
    precision: int


COINS: dict[str, Coin] = {
    "BTC": Coin("BTC", "BTC", 8),
    "LTC": Coin("LTC", "LTC", 8),
    "ETH": Coin("ETH", "ERC20", 8),
    "SOL": Coin("SOL", "SOL", 6),
    "USDT": Coin("USDT", "TRC20", 2),
}

DEFAULT_RATES: dict[str, Decimal] = {
    "BTC": Decimal("8500000"),
    "LTC": Decimal("7500"),
    "ETH": Decimal("320000"),
    "SOL": Decimal("14000"),
    "USDT": Decimal("82.43"),
}


def pretty_network(network: str) -> str:
    match = re.fullmatch(r"([A-Za-z]+)(\d+)", network.strip())
    if not match:
        return network
    return f"{match.group(1).upper()} {match.group(2)}"


def asset_label(code: str, network: str) -> str:
    pretty = pretty_network(network)
    if pretty.upper() == code.upper() or network.upper() == code.upper():
        return code
    return f"{code} ({pretty})"
