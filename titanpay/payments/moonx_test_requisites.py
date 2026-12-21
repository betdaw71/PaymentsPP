"""Тестовые реквизиты PSB / Uralsib / Gazprombank только для мерчанта moonx."""
from __future__ import annotations

from django.conf import settings

MOONX_USERNAME = "moonx"
MOONX_TEST_PS = frozenset({"PSB", "URALSIB", "GAZPROMBANK"})


def moonx_test_trader_username() -> str:
    return (getattr(settings, "MOONX_TEST_TRADER_USERNAME", None) or "").strip()


def is_moonx_test_trader_username(username: str | None) -> bool:
    expected = moonx_test_trader_username()
    if not expected:
        return False
    return (username or "").strip().lower() == expected.lower()


def _merchant_username(merchant) -> str:
    if merchant is None:
        return ""
    if isinstance(merchant, str):
        return merchant.strip()
    user = getattr(merchant, "user", None)
    return (getattr(user, "username", None) or "").strip()


def _ps_name(payment_system) -> str:
    if payment_system is None:
        return ""
    if isinstance(payment_system, str):
        return payment_system.strip()
    return (getattr(payment_system, "name", None) or "").strip()


def moonx_test_detail_allowed(trader_username: str | None, merchant, payment_system) -> bool:
    """Тестовый трейдер moonx_test отдаёт реквизит только moonx на трёх методах."""
    if not is_moonx_test_trader_username(trader_username):
        return True
    if _merchant_username(merchant).lower() != MOONX_USERNAME:
        return False
    return _ps_name(payment_system).upper() in MOONX_TEST_PS
