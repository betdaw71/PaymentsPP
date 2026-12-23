"""Уралсиб: переход в приложение и QR для платёжной страницы.

Ссылки совпадают с каскадом redirect-страницы конкурента для банка
``bank100000000026`` (UralsibPay): сначала схемы приложения, затем
веб-кабинет. Сумма и реквизиты в эти ссылки не подставляются.
"""
from __future__ import annotations

from typing import Any

# Код участника НСПК для Уралсиба. Не путать с Райффайзеном bank100000000007.
URALSIB_NSPK_CODE = "bank100000000026"
URALSIB_WEB_URL = "https://lk.digital.uralsib.ru/"
URALSIB_ONLINE_URL = "https://online.uralsib.ru/summary?page=1"

# Порядок как в preview WASM конкурента для TransSBP и TransBankCard.
URALSIB_DEEPLINKS = (
    f"{URALSIB_NSPK_CODE}://",
    "bankuralsib://",
    "uralsib://",
    URALSIB_WEB_URL,
    URALSIB_ONLINE_URL,
)


def is_uralsib_payment_system(name: str | None) -> bool:
    raw = (name or "").strip().lower()
    if not raw:
        return False
    compact = raw.replace(" ", "").replace("-", "").replace("_", "")
    if compact in {"uralsib", "уралсиб", "uralsibpay"}:
        return True
    return "uralsib" in raw or "уралсиб" in raw


def uralsib_deeplinks() -> list[str]:
    return list(URALSIB_DEEPLINKS)


def _qr_image(content: str) -> str:
    if not content:
        return ""
    from basics.qr_payload import _make_qr_data_uri

    return _make_qr_data_uri(content)


def build_uralsib_bank_action(*, locale: str = "ru") -> dict[str, Any]:
    links = uralsib_deeplinks()
    kk = locale == "kk"
    return {
        "id": "uralsib",
        "label": "Уралсиб ашу" if kk else "Открыть Уралсиб",
        "url": URALSIB_WEB_URL,
        "android_url": links[0],
        "urls": links,
        "hint": (
            "Алдымен Уралсиб қосымшасы, болмаса веб-кабинет ашылады."
            if kk
            else "Сначала откроется приложение Уралсиб, иначе веб-кабинет."
        ),
        "qr_payload": URALSIB_WEB_URL,
        "qr_image": _qr_image(URALSIB_WEB_URL),
    }
