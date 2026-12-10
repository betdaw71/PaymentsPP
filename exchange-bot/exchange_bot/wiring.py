from __future__ import annotations

from exchange_bot.config import Settings
from exchange_bot.providers.base import PaymentProvider
from exchange_bot.providers.http_provider import AiohttpTransport, HttpProvider, HttpTransport
from exchange_bot.providers.router import ProviderRouter
from exchange_bot.providers.sandbox import SandboxProvider
from exchange_bot.providers.titanpay import TitanPayProvider


def build_router(settings: Settings, transport: HttpTransport | None = None) -> ProviderRouter:
    http = transport or AiohttpTransport()
    providers: list[PaymentProvider] = []
    if settings.sandbox_enabled:
        providers.append(
            SandboxProvider(
                discount_percent=settings.sandbox_discount_percent,
                ttl_minutes=settings.payment_ttl_minutes,
                webhook_secret=settings.sandbox_webhook_secret,
                rub_min=settings.rub_min,
                rub_max=settings.rub_max,
            )
        )
    if settings.titanpay_base_url:
        providers.append(
            TitanPayProvider(
                base_url=settings.titanpay_base_url,
                token=settings.titanpay_token,
                private_key=settings.titanpay_private_key,
                callback_url=settings.titanpay_callback_url,
                methods=settings.titanpay_methods,
                banks=settings.titanpay_banks,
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
