"""Трансгран-реквизит трейдера: гео, банк и отбор под cross_border_currency заявки."""
from __future__ import annotations

from trade.routing.ps_names import psb_bank_ps_names, psb_sender_ps_names

# Методы, где трейдер включает «Трансгран» и указывает гео + банк.
TRANSGRAN_REQUISITE_PS = ("PSB", "Uralsib", "Gazprombank", "Ozon")

GEO_OPTIONS = ("TJS", "UZS", "VND", "BRL")

GEO_COUNTRY_RU = {
    "TJS": "Таджикистан",
    "UZS": "Узбекистан",
    "VND": "Вьетнам",
    "BRL": "Бразилия",
}

BANKS_BY_GEO = {
    "TJS": [
        "Vasl Bank",
        "Dushanbe City Bank",
        "Alif Bank",
        "Eskhata Bank",
        "Spitamen Bank",
        "IBT",
        "Babilon-M",
        "Tcell",
        "Megafon Tajikistan",
        "Other",
    ],
    "UZS": [
        "Uzcard",
        "Humo",
        "Kapitalbank",
        "Ipak Yuli Bank",
        "Hamkorbank",
        "Asaka Bank",
        "Other",
    ],
    "VND": [
        "Vietcombank",
        "Techcombank",
        "MB Bank",
        "ACB",
        "VPBank",
        "Other",
    ],
    "BRL": [
        "PIX",
        "Other",
    ],
}


def transgran_requisite_ps_names() -> set[str]:
    return set(TRANSGRAN_REQUISITE_PS)


def _ps_key(name: str | None) -> str:
    return (name or "").strip().upper()


def is_transgran_requisite_ps(name: str | None) -> bool:
    return _ps_key(name) in {_ps_key(item) for item in TRANSGRAN_REQUISITE_PS}


def normalize_geo(value) -> str:
    return str(value or "").strip().upper()


def banks_for_geo(geo: str) -> list[str]:
    return list(BANKS_BY_GEO.get(normalize_geo(geo), []))


def requisite_form_fields() -> dict:
    """Реквизит группы: карта и телефон. Трансгран, гео и банк задаются на группе."""
    return {
        "card_number": {"type": "number", "unique": False, "cash": False},
        # unique=False: кабинет показывает телефон на каждом реквизите, не только на первом.
        "phone": {"type": "text", "unique": False, "cash": False},
    }


def group_form_schema() -> dict:
    return {
        "geo_options": list(GEO_OPTIONS),
        "banks_by_geo": {geo: list(banks) for geo, banks in BANKS_BY_GEO.items()},
    }


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if value in (None, "", 0, "0", "false", "False", "off"):
        return False
    if isinstance(value, str) and value.strip().lower() in {"1", "true", "yes", "on"}:
        return True
    return bool(value)


def apply_transgran_fields(data: dict, ps_name: str | None) -> dict:
    """Реквизит трансгран-метода: карта или телефон. Гео и банк приходят с группы."""
    from rest_framework.exceptions import ValidationError

    if not is_transgran_requisite_ps(ps_name):
        data.pop("transgran", None)
        data.pop("transgran_geo", None)
        return data

    data.pop("transgran", None)
    data.pop("transgran_geo", None)
    has_card = bool(data.get("card_number"))
    has_phone = bool(data.get("phone"))
    if not has_card and not has_phone:
        raise ValidationError({"details": ["Укажите карту или телефон реквизита."]})
    return data


def apply_group_transgran_fields(data: dict, ps_name: str | None) -> dict:
    """Нормализует трансгран, гео и банк группы."""
    from rest_framework.exceptions import ValidationError

    if not is_transgran_requisite_ps(ps_name):
        data["transgran"] = False
        data["transgran_geo"] = ""
        data["bank_name"] = None
        return data

    enabled = _truthy(data.get("transgran"))
    data["transgran"] = enabled
    geo = normalize_geo(data.get("transgran_geo"))
    if not enabled:
        data["transgran_geo"] = ""
        data["bank_name"] = None
        return data

    if geo not in GEO_OPTIONS:
        raise ValidationError({"transgran_geo": ["Укажите гео трансграна: TJS, UZS, VND или BRL."]})
    data["transgran_geo"] = geo

    bank = data.get("bank_name")
    bank = bank.strip() if isinstance(bank, str) else bank
    if not bank:
        raise ValidationError({"bank_name": ["Укажите банк получателя."]})
    allowed = banks_for_geo(geo)
    if allowed and bank not in allowed:
        raise ValidationError({"bank_name": ["Этот банк не относится к выбранному гео."]})
    data["bank_name"] = bank
    return data


def stamp_detail_from_group(data: dict, group) -> dict:
    """Копирует трансгран группы на реквизит, чтобы роутинг и уникальность видели те же значения."""
    ps = getattr(group, "payment_system", None)
    ps_name = getattr(ps, "name", None)
    if not is_transgran_requisite_ps(ps_name):
        data["transgran"] = False
        data["transgran_geo"] = ""
        return data

    enabled = bool(getattr(group, "transgran", False))
    data["transgran"] = enabled
    data["transgran_geo"] = normalize_geo(getattr(group, "transgran_geo", "")) if enabled else ""
    if enabled:
        data["bank_name"] = getattr(group, "bank_name", None) or None
    return data


def detail_destination_geo(detail) -> str:
    """Гео реквизита. Старые PSB / Vasl / Dushanbe без флага считаются Таджикистаном."""
    group = getattr(detail, "group", None)
    if group is not None and getattr(group, "transgran", False):
        return normalize_geo(getattr(group, "transgran_geo", ""))
    if getattr(detail, "transgran", False):
        return normalize_geo(getattr(detail, "transgran_geo", ""))

    group = getattr(detail, "group", None)
    ps = getattr(group, "payment_system", None) if group is not None else None
    group_name = _ps_key(getattr(ps, "name", None))
    if group_name in {_ps_key(item) for item in psb_bank_ps_names()}:
        return "TJS"
    if group_name in {_ps_key(item) for item in psb_sender_ps_names()}:
        return "TJS"
    return ""


def detail_matches_order_geo(detail, order_geo: str, sender_ps_name: str | None) -> bool:
    """Живой реквизит подходит к гео заявки.

    Заявка с гео берёт только реквизит этого гео.
    Заявка PSB / Uralsib / Gazprombank без гео по-прежнему берёт таджикский реквизит,
    но не реквизит другого гео.
    """
    sender = _ps_key(sender_ps_name)
    known = {_ps_key(item) for item in transgran_requisite_ps_names()} | {
        _ps_key(item) for item in psb_bank_ps_names()
    }
    if sender == "TBANK":
        group = getattr(detail, "group", None)
        ps = getattr(group, "payment_system", None) if group is not None else None
        if _ps_key(getattr(ps, "name", None)) not in {_ps_key(item) for item in psb_bank_ps_names()}:
            return True
    elif sender not in known:
        return True

    dest = detail_destination_geo(detail)
    wanted = normalize_geo(order_geo)
    if wanted:
        return dest == wanted

    group = getattr(detail, "group", None)
    flagged = bool(getattr(detail, "transgran", False) or (group is not None and getattr(group, "transgran", False)))
    if flagged and dest and dest != "TJS":
        return False
    return True


def filter_details_for_order_geo(details, order_geo: str, sender_ps_name: str | None):
    sender = (sender_ps_name or "").strip()
    known = {_ps_key(item) for item in transgran_requisite_ps_names()} | {
        _ps_key(item) for item in psb_bank_ps_names()
    }
    if _ps_key(sender) not in known and _ps_key(sender) != "TBANK":
        return details
    matched_ids = [
        detail.id
        for detail in details.select_related("group", "group__payment_system")
        if detail_matches_order_geo(detail, order_geo, sender)
    ]
    return details.filter(id__in=matched_ids)
