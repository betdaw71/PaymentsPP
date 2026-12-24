"""
Апелляции: саппорт-группы мерчанта pipaym и трейдера mnotka.

Создаёт контрагентов (без печати API-токена) и показывает, какие чаты ещё
не привязаны. После скрипта бота нужно добавить в обе группы и выполнить /init.

Запуск:
  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_mnotka_pipaym_appeal.py

Переопределение:
  MERCHANT_USERNAME=pipaym
  TRADER_USERNAME=mnotka

Дальше в Telegram:
  1. Добавить апелляционного бота в группу pipaym и в группу mnotka.
     Бот должен видеть обычные сообщения: выключить privacy mode или сделать админом.
  2. В группе pipaym: /init <uuid мерчанта>
  3. В группе mnotka: /init <uuid трейдера>
  4. PSB-апелляции pipaym уходят в чат mnotka.
     C2CKZT у pipaym идёт в Astrum — чат Astrum должен быть уже /init.
"""
from __future__ import annotations

import os

from appeals.models import AppealCounterparty, AppealCounterpartyRole, AppealTelegramChat
from basics.models import Trader
from merchant.models import Merchant
from payments.psp_payin import _psp_provider_for_trader

MERCHANT_USERNAME = (os.environ.get("MERCHANT_USERNAME") or "pipaym").strip() or "pipaym"
MERCHANT_COUNTERPARTY_NAME = (
    os.environ.get("MERCHANT_COUNTERPARTY_NAME") or "PiPayM"
).strip() or "PiPayM"
TRADER_USERNAME = (os.environ.get("TRADER_USERNAME") or "mnotka").strip() or "mnotka"
TRADER_COUNTERPARTY_NAME = (
    os.environ.get("TRADER_COUNTERPARTY_NAME") or TRADER_USERNAME
).strip() or TRADER_USERNAME


def ensure_merchant_counterparty(
    username: str = MERCHANT_USERNAME,
    name: str = MERCHANT_COUNTERPARTY_NAME,
) -> AppealCounterparty | None:
    merchant = Merchant.objects.filter(user__username=username).first()
    if merchant is None:
        print(f"ERROR: merchant {username!r} not found")
        return None
    cp, created = AppealCounterparty.objects.get_or_create(
        merchant=merchant,
        role=AppealCounterpartyRole.MERCHANT,
        defaults={"name": name},
    )
    if not cp.is_active:
        cp.is_active = True
        cp.save(update_fields=["is_active"])
    tag = "+" if created else "~"
    print(f"  {tag} Merchant {cp.name}: uuid={cp.id}")
    print(f"    → в группе {username}: /init {cp.id}")
    return cp


def ensure_trader_counterparty(
    username: str = TRADER_USERNAME,
    name: str = TRADER_COUNTERPARTY_NAME,
) -> AppealCounterparty | None:
    trader = Trader.objects.filter(user__username=username).select_related("user").first()
    if trader is None:
        print(f"ERROR: trader {username!r} not found")
        return None
    psp_key, _ = _psp_provider_for_trader(trader)
    if psp_key:
        print(
            f"ERROR: trader {username!r} is PSP {psp_key!r}; "
            "для живого трейдера нужен локальный username, не PSP-ключ"
        )
        return None
    cp, created = AppealCounterparty.objects.get_or_create(
        role=AppealCounterpartyRole.PROVIDER,
        trader_username=username,
        defaults={"name": name},
    )
    if not cp.is_active:
        cp.is_active = True
        cp.save(update_fields=["is_active"])
    tag = "+" if created else "~"
    print(f"  {tag} Provider trader {username}: uuid={cp.id}")
    print(f"    → в группе {username}: /init {cp.id}")
    return cp


def _print_chat(cp: AppealCounterparty | None, expected_role: str) -> None:
    if cp is None:
        print(f"  НЕТ контрагента ({expected_role})")
        return
    chats = list(
        AppealTelegramChat.objects.filter(counterparty=cp, is_active=True).order_by("created_at")
    )
    if not chats:
        print(f"  НЕТ чата {cp.role} {cp.name}: выполните /init {cp.id}")
        return
    for chat in chats:
        print(f"  OK  {cp.role} {cp.name} chat={chat.telegram_chat_id} {chat.title}")


def run() -> dict:
    print("=" * 60)
    print(f"Appeal groups: merchant={MERCHANT_USERNAME} trader={TRADER_USERNAME}")
    print("=" * 60)
    merchant_cp = ensure_merchant_counterparty()
    trader_cp = ensure_trader_counterparty()
    print("\n=== Чаты ===")
    _print_chat(merchant_cp, "merchant")
    _print_chat(trader_cp, "provider")
    print("\nГотово. Добавьте бота в обе группы и выполните /init с uuid выше.")
    return {"merchant": merchant_cp, "trader": trader_cp}


run()
