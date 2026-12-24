"""Банки, с которых группа Vasl Bank принимает заявки."""
from __future__ import annotations

from django.db.models import QuerySet

# Порядок как в кабинете. Пустой список на старой группе значит все эти банки.
VASL_SENDER_BANKS = ("PSB", "Uralsib", "Gazprombank", "Ozon", "TBank")

_ALIASES = {
    "PSB": "PSB",
    "URALSIB": "Uralsib",
    "GAZPROM": "Gazprombank",
    "GAZPROMBANK": "Gazprombank",
    "OZON": "Ozon",
    "TBANK": "TBank",
    "T-BANK": "TBank",
    "TINKOFF": "TBank",
}


def vasl_sender_banks() -> list[str]:
    return list(VASL_SENDER_BANKS)


def is_vasl_group_ps(name: str | None) -> bool:
    return (name or "").strip().casefold() == "vasl bank"


def canonical_sender_bank(name: str | None) -> str:
    key = (name or "").strip().upper()
    return _ALIASES.get(key, (name or "").strip())


def is_vasl_sender_order(name: str | None) -> bool:
    return canonical_sender_bank(name) in VASL_SENDER_BANKS


def normalize_sender_banks(raw) -> list[str]:
    if raw in (None, ""):
        return []
    if isinstance(raw, str):
        parts = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, (list, tuple)):
        parts = list(raw)
    else:
        raise ValueError("allowed_sender_banks must be a list")
    allowed = set(VASL_SENDER_BANKS)
    normalized = []
    unknown = []
    for part in parts:
        bank = canonical_sender_bank(str(part))
        if bank not in allowed:
            unknown.append(str(part))
            continue
        if bank not in normalized:
            normalized.append(bank)
    if unknown:
        raise ValueError("unknown sender banks: " + ", ".join(unknown))
    return normalized


def effective_sender_banks(group) -> list[str]:
    if not getattr(group, "sender_banks_restricted", False):
        return vasl_sender_banks()
    raw = getattr(group, "allowed_sender_banks", None) or []
    try:
        return normalize_sender_banks(raw)
    except ValueError:
        return []


def group_accepts_sender(group, sender_name: str | None) -> bool:
    ps = getattr(group, "payment_system", None)
    ps_name = getattr(ps, "name", None) if ps is not None else ""
    if not is_vasl_group_ps(ps_name):
        return True
    if not is_vasl_sender_order(sender_name):
        return True
    return canonical_sender_bank(sender_name) in effective_sender_banks(group)


def filter_groups_for_vasl_sender(groups: QuerySet, sender_name: str | None) -> QuerySet:
    if not is_vasl_sender_order(sender_name):
        return groups
    blocked = [
        group.id
        for group in groups.select_related("payment_system")
        if not group_accepts_sender(group, sender_name)
    ]
    if not blocked:
        return groups
    return groups.exclude(id__in=blocked)


def apply_group_sender_banks(attrs: dict, ps_name: str | None) -> None:
    if not is_vasl_group_ps(ps_name):
        attrs.pop("allowed_sender_banks", None)
        attrs.pop("sender_banks_restricted", None)
        return
    if "allowed_sender_banks" not in attrs:
        attrs.pop("sender_banks_restricted", None)
        return
    attrs["allowed_sender_banks"] = normalize_sender_banks(attrs.get("allowed_sender_banks"))
    attrs["sender_banks_restricted"] = True
