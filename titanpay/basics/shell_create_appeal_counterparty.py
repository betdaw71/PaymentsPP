"""
Создать контрагентов апелляций и пользователя appeal_bot для API.

Тестовый стенд (по умолчанию):
  MERCHANT_USERNAME=lunatrixpay
  TEST_TRADER_USERNAME=kzt_c2c_test

Запуск:
  docker compose exec -T app python manage.py shell < titanpay/basics/shell_create_appeal_counterparty.py

Или с переопределением:
  docker compose exec -T \
    -e MERCHANT_USERNAME=lunatrixpay \
    -e TEST_TRADER_USERNAME=kzt_c2c_test \
    app python manage.py shell < titanpay/basics/shell_create_appeal_counterparty.py
"""
import os
import uuid

from django.contrib.auth.models import User
from rest_framework.authtoken.models import Token

from appeals.models import AppealCounterparty, AppealCounterpartyRole
from basics.models import Trader
from bots.models import TGBot
from merchant.models import Merchant
from payments.psp_payin import _psp_provider_for_trader

MERCHANT_USERNAME = os.environ.get("MERCHANT_USERNAME", "").strip()
MERCHANT_COUNTERPARTY_NAME = os.environ.get("MERCHANT_COUNTERPARTY_NAME", "").strip()
DEFAULT_MERCHANTS = [
    ("aggrepay", "Aggrepay"),
    ("melbet", "Melbet"),
    ("mostbet", "Mostbet"),
    ("pandapay", "PandaPay"),
    ("alemkredit", "Alemkredit"),
    ("lunatrixpay", "LunatrixPay"),
    ("pipaym", "PiPayM"),
]
LIVE_TRADERS = [
    ("resdfe", "resdfe"),
    ("resdfe1", "resdfe1"),
    ("mnotka", "mnotka"),
    ("clownpay", "clownpay"),
]
TEST_TRADER_USERNAME = os.environ.get("TEST_TRADER_USERNAME", "kzt_c2c_test")
TEST_TRADER_COUNTERPARTY_NAME = os.environ.get(
    "TEST_TRADER_COUNTERPARTY_NAME",
    f"Test trader {TEST_TRADER_USERNAME}",
)

PROVIDERS = [
    {"name": "Astrum", "psp_provider": "astrum"},
    {"name": "PatriotPay", "psp_provider": "patriotpay"},
    {"name": "GiPay", "psp_provider": "gipay"},
    {"name": "VisionX Pay", "psp_provider": "visionx"},
    {"name": "BitZone", "psp_provider": "bitzone"},
    {"name": "Protocol", "psp_provider": "protocol"},
    {"name": "PayPlat", "psp_provider": "payplat"},
    {"name": "Prochub", "psp_provider": "prochub"},
    {"name": "Nexus", "psp_provider": "nexus"},
]


def ensure_appeal_bot_user():
    user, created = User.objects.get_or_create(username="appeal_bot_user")
    if created:
        user.set_password(str(uuid.uuid4()))
        user.save()
    TGBot.objects.get_or_create(user=user)
    token, _ = Token.objects.get_or_create(user=user)
    print(f"appeal_bot_user API token: {token.key}")
    print("→ добавьте в .env: APPEAL_BOT_API_TOKEN=<этот токен>")
    return token.key


def ensure_merchant_counterparty(username: str | None = None, name: str | None = None):
    username = (username or MERCHANT_USERNAME or "").strip()
    if not username:
        return None
    merchant = Merchant.objects.filter(user__username=username).first()
    if merchant is None:
        print(f"WARN: merchant {username!r} not found — пропускаем")
        return None

    display = (name or MERCHANT_COUNTERPARTY_NAME or username).strip()
    cp, created = AppealCounterparty.objects.get_or_create(
        merchant=merchant,
        role=AppealCounterpartyRole.MERCHANT,
        defaults={"name": display},
    )
    print(f"Merchant {cp.name}: uuid={cp.id}")
    print(f"  → в группе мерчанта: /init {cp.id}")
    return cp


def ensure_live_trader(username: str, display: str):
    trader = Trader.objects.filter(user__username=username).first()
    if trader is None:
        print(f"WARN: trader {username!r} not found — пропускаем")
        return None
    psp_key, _ = _psp_provider_for_trader(trader)
    if psp_key:
        cp, _created = AppealCounterparty.objects.get_or_create(
            role=AppealCounterpartyRole.PROVIDER,
            psp_provider=psp_key,
            defaults={"name": display},
        )
        print(f"Provider PSP {psp_key} ({username}): uuid={cp.id}")
        print(f"  → в группе провайдера: /init {cp.id}")
        return cp
    cp, _created = AppealCounterparty.objects.get_or_create(
        role=AppealCounterpartyRole.PROVIDER,
        trader_username=username,
        defaults={"name": display},
    )
    print(f"Provider trader {username}: uuid={cp.id}")
    print(f"  → в группе провайдера: /init {cp.id}")
    return cp


def ensure_test_trader_counterparty():
    trader = Trader.objects.filter(user__username=TEST_TRADER_USERNAME).first()
    if trader is None:
        print(f"WARN: trader {TEST_TRADER_USERNAME!r} not found — пропускаем провайдерский контрагент")
        return None

    psp_key, _ = _psp_provider_for_trader(trader)
    if psp_key:
        cp, created = AppealCounterparty.objects.get_or_create(
            role=AppealCounterpartyRole.PROVIDER,
            psp_provider=psp_key,
            defaults={"name": f"{TEST_TRADER_COUNTERPARTY_NAME} ({psp_key})"},
        )
        print(f"Provider PSP {psp_key}: uuid={cp.id}")
        print(f"  → в группе провайдера: /init {cp.id}")
        return cp

    cp, created = AppealCounterparty.objects.get_or_create(
        role=AppealCounterpartyRole.PROVIDER,
        trader_username=TEST_TRADER_USERNAME,
        defaults={"name": TEST_TRADER_COUNTERPARTY_NAME},
    )
    print(f"Provider local trader {TEST_TRADER_USERNAME}: uuid={cp.id}")
    print(f"  → в группе провайдера: /init {cp.id}")
    return cp


def ensure_provider_counterparties():
    for item in PROVIDERS:
        cp, created = AppealCounterparty.objects.get_or_create(
            role=AppealCounterpartyRole.PROVIDER,
            psp_provider=item["psp_provider"],
            defaults={"name": item["name"]},
        )
        print(f"Provider {item['name']}: uuid={cp.id}")


def print_chat_status():
    print("\n=== Чаты апелляционного бота ===")
    rows = AppealCounterparty.objects.filter(is_active=True).order_by("role", "name")
    for cp in rows:
        chats = list(cp.telegram_chats.filter(is_active=True))
        who = cp.psp_provider or cp.trader_username or (cp.merchant.user.username if cp.merchant_id and cp.merchant.user_id else "")
        if chats:
            for chat in chats:
                print(f"OK  {cp.role:8} {cp.name} [{who}] chat={chat.telegram_chat_id} {chat.title}")
        else:
            print(f"НЕТ {cp.role:8} {cp.name} [{who}]  /init {cp.id}")


print("=== Appeal bot setup ===")
ensure_appeal_bot_user()
if MERCHANT_USERNAME:
    ensure_merchant_counterparty(MERCHANT_USERNAME, MERCHANT_COUNTERPARTY_NAME)
else:
    for username, display in DEFAULT_MERCHANTS:
        ensure_merchant_counterparty(username, display)
for username, display in LIVE_TRADERS:
    ensure_live_trader(username, display)
ensure_test_trader_counterparty()
print("\n--- PSP-провайдеры ---")
ensure_provider_counterparties()
print_chat_status()
print("\nГотово. Бота добавить в чат и написать там /init <uuid> из строки НЕТ.")
