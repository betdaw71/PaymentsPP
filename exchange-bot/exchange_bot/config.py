from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from exchange_bot.catalog import DEFAULT_RATES
from exchange_bot.providers.titanpay import TitanBank, TitanMethod


def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _dec(name: str, default: Decimal) -> Decimal:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return Decimal(raw.strip())


def _ids(name: str) -> tuple[int, ...]:
    raw = os.getenv(name, "")
    values = []
    for part in raw.split(","):
        part = part.strip()
        if part:
            values.append(int(part))
    return tuple(values)


def parse_titan_methods(raw: str) -> tuple[TitanMethod, ...]:
    methods: list[TitanMethod] = []
    for chunk in raw.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = [part.strip() for part in chunk.split("|")]
        if len(parts) < 5:
            raise ValueError(
                "TITANPAY_METHODS item must be payment_system|title|kind|min|max"
            )
        methods.append(
            TitanMethod(
                payment_system=parts[0],
                title=parts[1],
                kind=parts[2],
                min_amount=Decimal(parts[3]),
                max_amount=Decimal(parts[4]),
            )
        )
    return tuple(methods)


def parse_titan_banks(raw: str) -> tuple[TitanBank, ...]:
    banks: list[TitanBank] = []
    for chunk in raw.split("|"):
        chunk = chunk.strip()
        if not chunk:
            continue
        title, _, system = chunk.partition(":")
        if not system:
            raise ValueError("TITANPAY_BANKS item must be Title:PaymentSystem")
        banks.append(TitanBank(title=title.strip(), payment_system=system.strip()))
    return tuple(banks)


@dataclass
class Settings:
    brand: str = "EXCHANGE"
    bot_token: str = ""
    bot_username: str = "exchange_bot"
    database_path: str = "data/bot.sqlite3"
    admin_ids: tuple[int, ...] = ()
    rub_min: Decimal = Decimal("1000")
    rub_max: Decimal = Decimal("30000")
    payment_ttl_minutes: int = 15
    commission_percent: Decimal = Decimal("3")
    referral_percent: Decimal = Decimal("10")
    rates: dict[str, Decimal] = field(default_factory=lambda: dict(DEFAULT_RATES))
    operator_url: str = ""
    manager_url: str = ""
    chat_admin_url: str = ""
    channel_url: str = ""
    reviews_url: str = ""
    chat_url: str = ""
    rules_url: str = ""
    vpn_url: str = ""
    sandbox_enabled: bool = True
    sandbox_discount_percent: Decimal = Decimal("2.6")
    sandbox_webhook_secret: str = "sandbox-secret"
    titanpay_base_url: str = ""
    titanpay_token: str = ""
    titanpay_private_key: str = ""
    titanpay_gate: str = ""
    titanpay_callback_url: str = ""
    titanpay_success_url: str = ""
    titanpay_failed_url: str = ""
    titanpay_ftd: bool = False
    titanpay_currency: str = "RUB"
    titanpay_methods: tuple[TitanMethod, ...] = ()
    titanpay_banks: tuple[TitanBank, ...] = ()
    titanpay_bank_min: Decimal = Decimal("1000")
    titanpay_bank_max: Decimal = Decimal("30000")
    extra_providers: tuple[dict, ...] = ()
    webhook_host: str = "0.0.0.0"
    webhook_port: int = 8080
    public_base_url: str = ""
    payout_mode: str = "manual"
    payout_url: str = ""
    payout_token: str = ""
    payout_webhook_secret: str = ""
    tron_private_key: str = ""
    tron_api_url: str = "https://api.trongrid.io"
    tron_api_key: str = ""
    tron_usdt_contract: str = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"

    @classmethod
    def from_env(cls) -> Settings:
        rates = dict(DEFAULT_RATES)
        raw_rates = os.getenv("RATES_JSON", "").strip()
        if raw_rates:
            parsed = json.loads(raw_rates)
            rates.update({str(key).upper(): Decimal(str(value)) for key, value in parsed.items()})
        extra_raw = os.getenv("EXTRA_PROVIDERS_JSON", "").strip()
        extra = tuple(json.loads(extra_raw)) if extra_raw else ()
        titan_url = os.getenv("TITANPAY_BASE_URL", "").strip()
        sandbox_default = not titan_url and not extra
        public_base = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
        callback = os.getenv("TITANPAY_CALLBACK_URL", "").strip()
        if not callback and public_base:
            callback = f"{public_base}/webhooks/providers/titanpay"
        return cls(
            brand=os.getenv("BOT_BRAND", "EXCHANGE").strip() or "EXCHANGE",
            bot_token=os.getenv("BOT_TOKEN", "").strip(),
            bot_username=os.getenv("BOT_USERNAME", "exchange_bot").strip().lstrip("@"),
            database_path=os.getenv("DATABASE_PATH", "data/bot.sqlite3"),
            admin_ids=_ids("ADMIN_IDS"),
            rub_min=_dec("RUB_MIN", Decimal("1000")),
            rub_max=_dec("RUB_MAX", Decimal("30000")),
            payment_ttl_minutes=int(os.getenv("PAYMENT_TTL_MINUTES", "15")),
            commission_percent=_dec("COMMISSION_PERCENT", Decimal("3")),
            referral_percent=_dec("REFERRAL_PERCENT", Decimal("10")),
            rates=rates,
            operator_url=os.getenv("OPERATOR_URL", "").strip(),
            manager_url=os.getenv("MANAGER_URL", "").strip(),
            chat_admin_url=os.getenv("CHAT_ADMIN_URL", "").strip(),
            channel_url=os.getenv("CHANNEL_URL", "").strip(),
            reviews_url=os.getenv("REVIEWS_URL", "").strip(),
            chat_url=os.getenv("CHAT_URL", "").strip(),
            rules_url=os.getenv("RULES_URL", "").strip(),
            vpn_url=os.getenv("VPN_URL", "").strip(),
            sandbox_enabled=_flag("SANDBOX_PROVIDER", sandbox_default),
            sandbox_discount_percent=_dec("SANDBOX_DISCOUNT_PERCENT", Decimal("2.6")),
            sandbox_webhook_secret=os.getenv("SANDBOX_WEBHOOK_SECRET", "sandbox-secret"),
            titanpay_base_url=titan_url,
            titanpay_token=os.getenv("TITANPAY_TOKEN", "").strip(),
            titanpay_private_key=os.getenv("TITANPAY_PRIVATE_KEY", "").strip(),
            titanpay_gate=os.getenv("TITANPAY_GATE", "").strip(),
            titanpay_callback_url=callback,
            titanpay_success_url=os.getenv("TITANPAY_SUCCESS_URL", "").strip(),
            titanpay_failed_url=os.getenv("TITANPAY_FAILED_URL", "").strip(),
            titanpay_ftd=_flag("TITANPAY_FTD", False),
            titanpay_currency=os.getenv("TITANPAY_CURRENCY", "RUB").strip() or "RUB",
            titanpay_methods=parse_titan_methods(os.getenv("TITANPAY_METHODS", "")),
            titanpay_banks=parse_titan_banks(os.getenv("TITANPAY_BANKS", "")),
            titanpay_bank_min=_dec("TITANPAY_BANK_MIN", Decimal("1000")),
            titanpay_bank_max=_dec("TITANPAY_BANK_MAX", Decimal("30000")),
            extra_providers=extra,
            webhook_host=os.getenv("WEBHOOK_HOST", "0.0.0.0"),
            webhook_port=int(os.getenv("WEBHOOK_PORT", "8080")),
            public_base_url=public_base,
            payout_mode=os.getenv("PAYOUT_MODE", "manual").strip().lower() or "manual",
            payout_url=os.getenv("PAYOUT_URL", "").strip(),
            payout_token=os.getenv("PAYOUT_TOKEN", "").strip(),
            payout_webhook_secret=os.getenv("PAYOUT_WEBHOOK_SECRET", "").strip(),
            tron_private_key=os.getenv("TRON_PRIVATE_KEY", "").strip(),
            tron_api_url=os.getenv("TRON_API_URL", "https://api.trongrid.io").strip() or "https://api.trongrid.io",
            tron_api_key=os.getenv("TRON_API_KEY", "").strip(),
            tron_usdt_contract=os.getenv("TRON_USDT_CONTRACT", "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t").strip(),
        )

    def ensure_database_dir(self) -> None:
        path = Path(self.database_path)
        if path.parent and str(path.parent) not in {"", "."}:
            path.parent.mkdir(parents=True, exist_ok=True)
