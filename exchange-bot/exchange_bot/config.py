from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path

from exchange_bot.catalog import DEFAULT_RATES
from exchange_bot.providers.titanpay import TitanBank, TitanMethod


def _first_env(*names: str, default: str = "") -> str:
    for name in names:
        raw = os.getenv(name)
        if raw is not None and str(raw).strip() != "":
            return str(raw).strip()
    return default


def _flag_any(names: tuple[str, ...], default: bool) -> bool:
    for name in names:
        raw = os.getenv(name)
        if raw is not None and raw != "":
            return raw.strip().lower() in {"1", "true", "yes", "on"}
    return default


def _dec_any(names: tuple[str, ...], default: Decimal) -> Decimal:
    raw = _first_env(*names)
    if raw == "":
        return default
    return Decimal(raw)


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
    return _ids_from_text(os.getenv(name, ""))


def _ids_from_text(raw: str) -> tuple[int, ...]:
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
                "AVAPAY_METHODS item must be payment_system|title|kind|min|max"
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


def normalize_username(raw: str) -> str:
    name = str(raw or "").strip().lstrip("@")
    if name.lower() in ("", "exchange_bot", "rubix_bot"):
        return "rubix_exchange_bot"
    return name


def parse_titan_banks(raw: str) -> tuple[TitanBank, ...]:
    banks: list[TitanBank] = []
    for chunk in raw.split("|"):
        chunk = chunk.strip()
        if not chunk:
            continue
        title, _, system = chunk.partition(":")
        if not system:
            raise ValueError("AVAPAY_BANKS item must be Title:PaymentSystem")
        banks.append(TitanBank(title=title.strip(), payment_system=system.strip()))
    return tuple(banks)


@dataclass
class Settings:
    brand: str = "Rubix"
    bot_token: str = field(default="", repr=False)
    bot_username: str = "rubix_exchange_bot"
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
    sandbox_webhook_secret: str = field(default="sandbox-secret", repr=False)
    titanpay_base_url: str = ""
    titanpay_token: str = field(default="", repr=False)
    titanpay_private_key: str = field(default="", repr=False)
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
    payout_token: str = field(default="", repr=False)
    payout_webhook_secret: str = field(default="", repr=False)
    tron_private_key: str = field(default="", repr=False)
    tron_api_url: str = "https://api.trongrid.io"
    tron_api_key: str = field(default="", repr=False)
    tron_usdt_contract: str = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
    screens: dict[str, str] = field(default_factory=dict)
    images: dict[str, str] = field(default_factory=dict)
    method_catalog: tuple[dict, ...] | None = None
    wallet_keys: dict[str, str] = field(default_factory=dict, repr=False)

    @classmethod
    def from_env(cls) -> Settings:
        rates = dict(DEFAULT_RATES)
        raw_rates = os.getenv("RATES_JSON", "").strip()
        if raw_rates:
            parsed = json.loads(raw_rates)
            rates.update({str(key).upper(): Decimal(str(value)) for key, value in parsed.items()})
        extra_raw = os.getenv("EXTRA_PROVIDERS_JSON", "").strip()
        extra = tuple(json.loads(extra_raw)) if extra_raw else ()
        titan_url = _first_env("AVAPAY_BASE_URL", "TITANPAY_BASE_URL")
        sandbox_default = not titan_url and not extra
        public_base = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
        callback = _first_env("AVAPAY_CALLBACK_URL", "TITANPAY_CALLBACK_URL")
        if not callback and public_base:
            callback = f"{public_base}/webhooks/providers/titanpay"
        return cls(
            brand=os.getenv("BOT_BRAND", "Rubix").strip() or "Rubix",
            bot_token=os.getenv("BOT_TOKEN", "").strip(),
            bot_username=normalize_username(os.getenv("BOT_USERNAME", "rubix_exchange_bot")),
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
            titanpay_token=_first_env("AVAPAY_TOKEN", "TITANPAY_TOKEN"),
            titanpay_private_key=_first_env("AVAPAY_PRIVATE_KEY", "TITANPAY_PRIVATE_KEY"),
            titanpay_gate=_first_env("AVAPAY_GATE", "TITANPAY_GATE"),
            titanpay_callback_url=callback,
            titanpay_success_url=_first_env("AVAPAY_SUCCESS_URL", "TITANPAY_SUCCESS_URL"),
            titanpay_failed_url=_first_env("AVAPAY_FAILED_URL", "TITANPAY_FAILED_URL"),
            titanpay_ftd=_flag_any(("AVAPAY_FTD", "TITANPAY_FTD"), False),
            titanpay_currency=_first_env("AVAPAY_CURRENCY", "TITANPAY_CURRENCY", default="RUB") or "RUB",
            titanpay_methods=parse_titan_methods(_first_env("AVAPAY_METHODS", "TITANPAY_METHODS")),
            titanpay_banks=parse_titan_banks(_first_env("AVAPAY_BANKS", "TITANPAY_BANKS")),
            titanpay_bank_min=_dec_any(("AVAPAY_BANK_MIN", "TITANPAY_BANK_MIN"), Decimal("1000")),
            titanpay_bank_max=_dec_any(("AVAPAY_BANK_MAX", "TITANPAY_BANK_MAX"), Decimal("30000")),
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

    def apply_remote(self, payload: dict) -> Settings:
        if not payload:
            return self
        payload = dict(payload)
        for public, stored in (
            ("avapay_base_url", "titanpay_base_url"),
            ("avapay_token", "titanpay_token"),
            ("avapay_private_key", "titanpay_private_key"),
            ("avapay_gate", "titanpay_gate"),
            ("avapay_callback_url", "titanpay_callback_url"),
            ("avapay_currency", "titanpay_currency"),
            ("avapay_ftd", "titanpay_ftd"),
        ):
            if public in payload and stored not in payload:
                payload[stored] = payload[public]
        updates: dict = {}

        def text(name: str, *, allow_empty: bool) -> None:
            if name not in payload or payload[name] is None:
                return
            value = str(payload[name]).strip()
            if value == "" and not allow_empty:
                return
            updates[name] = value

        text("brand", allow_empty=False)
        text("bot_username", allow_empty=False)
        text("bot_token", allow_empty=False)
        text("payout_mode", allow_empty=False)
        text("payout_url", allow_empty=True)
        text("payout_token", allow_empty=False)
        text("payout_webhook_secret", allow_empty=False)
        text("tron_private_key", allow_empty=False)
        text("tron_api_url", allow_empty=False)
        text("tron_api_key", allow_empty=False)
        text("tron_usdt_contract", allow_empty=False)
        text("titanpay_base_url", allow_empty=True)
        text("titanpay_token", allow_empty=False)
        text("titanpay_private_key", allow_empty=False)
        text("titanpay_gate", allow_empty=True)
        text("titanpay_callback_url", allow_empty=True)
        text("titanpay_currency", allow_empty=False)
        for name in (
            "operator_url",
            "manager_url",
            "chat_admin_url",
            "channel_url",
            "reviews_url",
            "chat_url",
            "rules_url",
            "vpn_url",
        ):
            text(name, allow_empty=True)
        for name in ("rub_min", "rub_max", "commission_percent", "referral_percent", "sandbox_discount_percent"):
            if name in payload and str(payload[name]).strip() != "":
                updates[name] = Decimal(str(payload[name]))
        if "payment_ttl_minutes" in payload and str(payload["payment_ttl_minutes"]).strip() != "":
            updates["payment_ttl_minutes"] = int(payload["payment_ttl_minutes"])
        if "sandbox_enabled" in payload:
            updates["sandbox_enabled"] = bool(payload["sandbox_enabled"])
        if "titanpay_ftd" in payload:
            updates["titanpay_ftd"] = bool(payload["titanpay_ftd"])
        if isinstance(payload.get("rates"), dict):
            rates = dict(self.rates)
            rates.update({str(key).upper(): Decimal(str(value)) for key, value in payload["rates"].items()})
            updates["rates"] = rates
        if isinstance(payload.get("screens"), dict):
            updates["screens"] = {str(key): str(value) for key, value in payload["screens"].items() if str(value).strip()}
        if isinstance(payload.get("images"), dict):
            updates["images"] = {str(key): str(value) for key, value in payload["images"].items() if str(value).strip()}
        if isinstance(payload.get("methods"), list):
            updates["method_catalog"] = tuple(payload["methods"])
        if isinstance(payload.get("wallet_keys"), dict):
            updates["wallet_keys"] = {
                str(key): str(value) for key, value in payload["wallet_keys"].items() if str(value).strip()
            }
        if "admin_ids" in payload:
            raw = payload["admin_ids"]
            if isinstance(raw, str):
                updates["admin_ids"] = _ids_from_text(raw)
            elif isinstance(raw, list):
                updates["admin_ids"] = tuple(int(item) for item in raw if str(item).strip())
        if "bot_username" in updates:
            updates["bot_username"] = normalize_username(updates["bot_username"])
        if "payout_mode" in updates:
            updates["payout_mode"] = updates["payout_mode"].lower()
        return replace(self, **updates)

    def ensure_database_dir(self) -> None:
        path = Path(self.database_path)
        if path.parent and str(path.parent) not in {"", "."}:
            path.parent.mkdir(parents=True, exist_ok=True)
