from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class Btn:
    text: str
    data: str | None = None
    url: str | None = None


@dataclass
class InEvent:
    user_id: int
    chat_id: int
    username: str | None = None
    text: str | None = None
    callback: str | None = None
    start_payload: str | None = None


@dataclass
class OutMessage:
    chat_id: int
    text: str
    inline: list[list[Btn]] | None = None
    show_menu: bool = False
    image: str | None = None


@dataclass
class User:
    tg_id: int
    chat_id: int
    username: str | None
    referrer_id: int | None
    bonus_balance: Decimal
    balance: Decimal
    step: str
    draft: dict
    created_at: str


@dataclass
class Order:
    id: int
    public_no: int
    user_id: int
    side: str
    asset: str
    network: str
    crypto_amount: Decimal
    quote_amount: Decimal
    pay_amount: Decimal
    original_pay_amount: Decimal
    rate: Decimal
    wallet: str
    method_code: str | None
    method_title: str | None
    method_kind: str | None
    provider_code: str | None
    provider_order_id: str | None
    upstream_method: str | None
    bank: str | None
    recipient: str | None
    card_number: str | None
    phone: str | None
    account: str | None
    qr_url: str | None
    payment_url: str | None
    requisite_method_title: str | None
    bonus_used: Decimal
    status: str
    cancel_reason: str | None
    expires_at: str | None
    created_at: str
    updated_at: str
    referral_credited: bool
    bonus_refunded: bool
    txid: str | None = None
    raw: dict = field(default_factory=dict)

    @property
    def merchant_order_id(self) -> str:
        return f"ex-{self.public_no}"
