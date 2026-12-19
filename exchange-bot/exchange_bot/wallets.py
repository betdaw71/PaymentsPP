from __future__ import annotations

import re

_BASE58 = r"[1-9A-HJ-NP-Za-km-z]"
_TRC20 = re.compile(rf"^T{_BASE58}{{33}}$")
_EVM = re.compile(r"^0x[a-fA-F0-9]{40}$")
_BTC = re.compile(r"^(bc1|[13])[a-zA-HJ-NP-Z0-9]{25,62}$")
_LTC = re.compile(r"^(ltc1|[LM3])[a-zA-HJ-NP-Z0-9]{25,62}$")
_SOL = re.compile(rf"^{_BASE58}{{32,44}}$")


def wallet_ok(address: str, network: str) -> bool:
    value = address.strip()
    net = network.upper()
    if net in {"TRC20", "TRC 20"}:
        return _TRC20.fullmatch(value) is not None
    if net in {"ERC20", "ERC 20", "ETH"}:
        return _EVM.fullmatch(value) is not None
    if net == "BTC":
        return _BTC.fullmatch(value) is not None
    if net == "LTC":
        return _LTC.fullmatch(value) is not None
    if net == "SOL":
        return _SOL.fullmatch(value) is not None and not value.startswith("T")
    return 16 <= len(value) <= 128 and " " not in value
