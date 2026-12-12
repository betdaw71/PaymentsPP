from __future__ import annotations

from decimal import Decimal

from exchange_bot.config import Settings
from exchange_bot.payout.http_treasury import HttpTreasury
from exchange_bot.payout.manual import ManualSettlement
from exchange_bot.payout.sandbox import SandboxSettlement
from exchange_bot.payout.tron import GatewaySettlement, TrongridTrc20Gateway
from exchange_bot.providers.base import PaymentProvider
from exchange_bot.providers.http_provider import AiohttpTransport, HttpProvider, HttpTransport
from exchange_bot.providers.router import ProviderRouter
from exchange_bot.providers.sandbox import SandboxProvider, offers_from_catalog
from exchange_bot.providers.titanpay import TitanBank, TitanMethod, TitanPayProvider


def build_router(settings: Settings, transport: HttpTransport | None = None) -> ProviderRouter:
    http = transport or AiohttpTransport()
    providers: list[PaymentProvider] = []
    if settings.sandbox_enabled:
        catalog = offers_from_catalog(settings.method_catalog) if settings.method_catalog is not None else None
        providers.append(
            SandboxProvider(
                discount_percent=settings.sandbox_discount_percent,
                ttl_minutes=settings.payment_ttl_minutes,
                webhook_secret=settings.sandbox_webhook_secret,
                rub_min=settings.rub_min,
                rub_max=settings.rub_max,
                catalog=catalog,
            )
        )
    if settings.titanpay_base_url:
        methods, banks = _titan_catalog(settings)
        providers.append(
            TitanPayProvider(
                base_url=settings.titanpay_base_url,
                token=settings.titanpay_token,
                private_key=settings.titanpay_private_key,
                callback_url=settings.titanpay_callback_url,
                methods=methods,
                banks=banks,
                bank_min=settings.titanpay_bank_min,
                bank_max=settings.titanpay_bank_max,
                currency=settings.titanpay_currency,
                ftd=settings.titanpay_ftd,
                gate=settings.titanpay_gate,
                success_url=settings.titanpay_success_url,
                failed_url=settings.titanpay_failed_url,
                transport=http,
            )
        )
    for spec in settings.extra_providers:
        providers.append(
            HttpProvider(
                code=str(spec["code"]),
                base_url=str(spec["base_url"]),
                token=str(spec.get("token") or ""),
                webhook_secret=str(spec.get("webhook_secret") or ""),
                transport=http,
                methods_path=str(spec.get("methods_path") or "/v1/methods"),
                issue_path=str(spec.get("issue_path") or "/v1/requisites"),
                cancel_path=str(spec.get("cancel_path") or "/v1/orders/{id}/cancel"),
                user_paid_path=str(spec.get("user_paid_path") or "/v1/orders/{id}/user-paid"),
            )
        )
    if not providers:
        providers.append(SandboxProvider())
    return ProviderRouter(providers)


def build_settlement(settings: Settings, transport: HttpTransport | None = None):
    mode = settings.payout_mode
    if mode == "manual":
        return ManualSettlement()
    if mode == "sandbox":
        return SandboxSettlement(settings.payout_webhook_secret)
    if mode == "http":
        if not settings.payout_url:
            raise SystemExit("Для PAYOUT_MODE=http задайте PAYOUT_URL")
        return HttpTreasury(
            base_url=settings.payout_url,
            token=settings.payout_token,
            webhook_secret=settings.payout_webhook_secret,
            transport=transport or AiohttpTransport(),
        )
    if mode == "tron":
        private_key = (settings.wallet_keys or {}).get("USDT|TRC20") or settings.tron_private_key
        if not private_key:
            raise SystemExit("Для PAYOUT_MODE=tron задайте TRON_PRIVATE_KEY")
        gateway = TrongridTrc20Gateway(
            private_key=private_key,
            api_url=settings.tron_api_url,
            api_key=settings.tron_api_key,
            contract=settings.tron_usdt_contract,
        )
        return GatewaySettlement({("USDT", "TRC20"): gateway})
    raise SystemExit(f"Неизвестный PAYOUT_MODE={mode}")


def _titan_catalog(settings: Settings) -> tuple[tuple, tuple]:
    if not settings.method_catalog:
        return settings.titanpay_methods, settings.titanpay_banks
    methods = []
    banks = []
    for item in settings.method_catalog:
        if not item.get("enabled", True):
            continue
        if item.get("kind") == "bank_group":
            for bank in item.get("banks") or []:
                title, _, system = str(bank).partition(":")
                if system:
                    banks.append(TitanBank(title=title.strip(), payment_system=system.strip()))
            continue
        system = str(item.get("payment_system") or "").strip()
        if not system:
            continue
        methods.append(
            TitanMethod(
                payment_system=system,
                title=str(item["title"]),
                kind=str(item.get("kind") or "card"),
                min_amount=Decimal(str(item["min"])),
                max_amount=Decimal(str(item["max"])),
            )
        )
    return (tuple(methods) or settings.titanpay_methods, tuple(banks) or settings.titanpay_banks)
