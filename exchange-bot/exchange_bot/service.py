from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN

from exchange_bot import keyboards, texts
from exchange_bot.buttons import (
    BTN_CABINET,
    BTN_CONTACTS,
    BTN_EXCHANGE,
    BTN_HELP,
    BTN_HISTORY,
    BTN_PARTNERS,
    BTN_QR,
    BTN_VPN,
    MENU_BUTTONS,
)
from exchange_bot.catalog import COINS, asset_label
from exchange_bot.config import Settings
from exchange_bot.db import ACTIVE_STATUSES, Database, iso
from exchange_bot.models import InEvent, Order, OutMessage, User
from exchange_bot.money import (
    RUB_QUANT,
    crypto_bounds,
    format_crypto,
    included_commission,
    parse_amount,
    percent_of,
    quote_buy,
)
from exchange_bot.payout.base import PayoutRequest, PayoutResult, PayoutUpdate
from exchange_bot.payout.manual import ManualSettlement
from exchange_bot.providers.base import (
    DealContext,
    InvalidSignature,
    MethodOffer,
    ProviderError,
    ProviderEvent,
    Requisite,
    RequisiteNotReady,
)
from exchange_bot.providers.router import ProviderRouter
from exchange_bot.wallets import wallet_ok

log = logging.getLogger(__name__)

IDLE = "idle"
CHOOSE_OP = "choose_op"
CHOOSE_CUR = "choose_cur"
ENTER_CUSTOM = "enter_custom"
ENTER_AMOUNT = "enter_amount"
CHOOSE_KIND = "choose_kind"
ENTER_WALLET = "enter_wallet"
CHOOSE_METHOD = "choose_method"
CHOOSE_BANK = "choose_bank"
CONFIRM = "confirm"
ORDER = "order"
CANCEL_REASON = "cancel_reason"


def new_draft() -> dict:
    return {
        "asset": None,
        "network": None,
        "precision": 8,
        "raw_amount": None,
        "crypto_amount": None,
        "quote_amount": None,
        "rate": None,
        "wallet": None,
        "offers": [],
        "method_index": None,
        "bank": None,
        "use_bonuses": False,
    }


class ExchangeApp:
    def __init__(self, db: Database, providers: ProviderRouter, settings: Settings, now=None, settlement=None) -> None:
        self.db = db
        self.providers = providers
        self.settings = settings
        self.settlement = settlement or ManualSettlement()
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._locks: dict[int, asyncio_lock_type()] = {}

    def _lock(self, user_id: int):
        lock = self._locks.get(user_id)
        if lock is None:
            import asyncio

            lock = asyncio.Lock()
            self._locks[user_id] = lock
        return lock

    async def handle(self, event: InEvent) -> list[OutMessage]:
        async with self._lock(event.user_id):
            return await self._handle(event)

    async def apply_payout_webhook(self, body: bytes, headers) -> list[OutMessage]:
        update = self.settlement.parse_webhook(body, headers)
        if update.type == "noop" or not update.idempotency_key:
            return []
        order = await self.db.get_by_merchant_order_id(update.idempotency_key)
        if order is None:
            log.info("payout webhook for unknown order %s", update.idempotency_key)
            return []
        async with self._lock(order.user_id):
            fresh = await self.db.get_by_merchant_order_id(update.idempotency_key)
            if fresh is None:
                return []
            buyer = await self.db.get_user(fresh.user_id)
            if buyer is None:
                return []
            return await self._apply_payout_update(buyer, fresh, update)

    async def apply_webhook(self, provider_code: str, body: bytes, headers) -> list[OutMessage]:
        provider = self.providers.get(provider_code)
        event = provider.parse_webhook(body, headers)
        return await self.apply_event(provider_code, event)

    async def apply_event(self, provider_code: str, event: ProviderEvent) -> list[OutMessage]:
        order = await self._find_order(provider_code, event)
        if order is None:
            log.info("webhook for unknown order provider=%s event=%s", provider_code, event.type)
            return []
        async with self._lock(order.user_id):
            fresh = await self._find_order(provider_code, event)
            if fresh is None:
                return []
            user = await self.db.get_user(fresh.user_id)
            if user is None:
                return []
            return await self._apply_to_order(user, fresh, event)

    async def _handle(self, event: InEvent) -> list[OutMessage]:
        texts.bind(self.settings)
        now = self.now()
        user = await self.db.upsert_user(event.user_id, event.chat_id, event.username, now)
        messages = await self._expire_if_needed(user, now)
        if event.start_payload:
            await self._capture_referrer(user, event.start_payload)
            user = await self.db.get_user(user.tg_id) or user
        text = (event.text or "").strip()
        if text.startswith("/start"):
            return messages + await self._start(user)
        if text.startswith("/payout"):
            return messages + await self._admin_retry_payout(user, text, now)
        if text.startswith("/sent"):
            return messages + await self._admin_sent(user, text, now)
        if event.callback:
            return messages + await self._callback(user, event.callback, now)
        if text in MENU_BUTTONS:
            return messages + await self._menu(user, text, now)
        if text:
            return messages + await self._text(user, text, now)
        return messages

    async def _start(self, user: User) -> list[OutMessage]:
        order = await self.db.active_order(user.tg_id)
        if order is not None:
            return [self._out(user, texts.start_text(self.settings), menu=True, image_key="start"), *self._order_view(user, order)]
        await self._set(user, IDLE, {})
        return [self._out(user, texts.start_text(self.settings), menu=True, image_key="start")]

    async def _menu(self, user: User, text: str, now: datetime) -> list[OutMessage]:
        del now
        if text == BTN_EXCHANGE:
            return await self._begin_exchange(user)
        if text == BTN_HISTORY:
            return [self._out(user, texts.history_intro(), keyboards.history_button(), menu=True)]
        if text == BTN_CABINET:
            invited = await self.db.count_referrals(user.tg_id)
            fresh = await self.db.get_user(user.tg_id) or user
            return [self._out(user, texts.cabinet_text(fresh, invited, self.settings), menu=True, image_key="cabinet")]
        if text == BTN_PARTNERS:
            invited = await self.db.count_referrals(user.tg_id)
            fresh = await self.db.get_user(user.tg_id) or user
            return [self._out(user, texts.partners_text(fresh, invited, self.settings), menu=True, image_key="partners")]
        if text == BTN_CONTACTS:
            return [self._out(user, texts.contacts_text(), keyboards.contacts(self.settings), image_key="contacts")]
        if text == BTN_HELP:
            return [self._out(user, texts.help_intro(self.settings), keyboards.help_buttons(self.settings), image_key="help")]
        if text == BTN_QR:
            return [self._out(user, texts.qr_text(), menu=True, image_key="qr")]
        if text == BTN_VPN:
            return [self._out(user, texts.vpn_text(self.settings), menu=True, image_key="vpn")]
        return [self._out(user, texts.idle_text(), menu=True)]

    async def _callback(self, user: User, data: str, now: datetime) -> list[OutMessage]:
        if data == "nolink":
            return [self._out(user, texts.missing_link_text())]
        if data == "manual":
            return [self._out(user, texts.manual_text())]
        if data == "qr":
            return [self._out(user, texts.qr_text())]
        if data == "hist":
            orders = await self.db.list_orders(user.tg_id)
            return [self._out(user, texts.history_list(orders))]
        if data == "op:buy":
            await self._set(user, CHOOSE_CUR, new_draft())
            return [self._out(user, "Какую валюту Вы хотите купить?", keyboards.currencies())]
        if data == "op:sell":
            await self._set(user, IDLE, {})
            return [self._out(user, texts.sell_text(), keyboards.operator(self.settings))]
        if data.startswith("cur:"):
            return await self._choose_currency(user, data.split(":", 1)[1])
        if data == "calc":
            return await self._calc(user)
        if data in {"kind:rub", "kind:crypto"}:
            return await self._accept_amount(user, data.split(":", 1)[1])
        if data.startswith("m:"):
            return await self._choose_method(user, int(data.split(":", 1)[1]))
        if data.startswith("b:"):
            return await self._choose_bank(user, int(data.split(":", 1)[1]))
        if data == "bonus":
            return await self._toggle_bonus(user)
        if data == "confirm":
            return await self._confirm(user, now)
        if data == "restart":
            return await self._begin_exchange(user, force=True)
        if data == "cancel":
            return await self._ask_cancel(user)
        if data.startswith("reason:"):
            return await self._cancel(user, data.split(":", 1)[1], now)
        if data == "paid":
            return await self._mark_paid(user, now)
        if data == "back":
            return await self._back(user)
        return [self._out(user, texts.idle_text(), menu=True)]

    async def _text(self, user: User, text: str, now: datetime) -> list[OutMessage]:
        del now
        if user.step == ENTER_CUSTOM:
            asset = text.upper().strip()
            await self._set(user, IDLE, {})
            return [self._out(user, texts.custom_asset_operator(asset[:20]), keyboards.operator(self.settings))]
        if user.step == ENTER_AMOUNT:
            amount = parse_amount(text)
            if amount is None:
                return [self._out(user, "Нужна сумма числом, например 5000 или 0.01")]
            user.draft["raw_amount"] = str(amount)
            rub_ok, crypto_ok, _, _ = self._range_flags(user.draft, amount)
            if rub_ok and crypto_ok:
                await self._set(user, CHOOSE_KIND, user.draft)
                return [self._out(user, texts.ambiguous_text(str(amount), user.draft["asset"]), keyboards.ambiguous(format_amount_button(amount)))]
            if rub_ok:
                return await self._accept_amount(user, "rub")
            if crypto_ok:
                return await self._accept_amount(user, "crypto")
            return [self._out(user, self._bad_amount(user.draft), keyboards.calc_button())]
        if user.step == ENTER_WALLET:
            return await self._take_wallet(user, text)
        if user.step == ORDER:
            return self._order_view(user, await self.db.active_order(user.tg_id)) or [
                self._out(user, texts.idle_text(), menu=True)
            ]
        return [self._out(user, texts.idle_text(), menu=True)]

    async def _begin_exchange(self, user: User, force: bool = False) -> list[OutMessage]:
        order = await self.db.active_order(user.tg_id)
        if order is not None and not force:
            return [self._out(user, texts.active_order_text(order)), *self._order_view(user, order)]
        if order is not None and force:
            return [self._out(user, texts.active_order_text(order)), *self._order_view(user, order)]
        await self._set(user, CHOOSE_OP, {})
        return [self._out(user, texts.operation_text(self.settings), keyboards.operations(), image_key="exchange")]

    async def _choose_currency(self, user: User, code: str) -> list[OutMessage]:
        if user.step not in {CHOOSE_CUR, CHOOSE_OP, IDLE, ENTER_AMOUNT}:
            order = await self.db.active_order(user.tg_id)
            if order is not None:
                return [self._out(user, texts.active_order_text(order)), *self._order_view(user, order)]
        if code == "OTHER":
            await self._set(user, ENTER_CUSTOM, new_draft())
            return [self._out(user, texts.custom_asset_prompt())]
        coin = COINS.get(code)
        if coin is None:
            return [self._out(user, "Эта валюта недоступна.", keyboards.currencies())]
        if coin.code not in self.settings.rates:
            return [self._out(user, f"Курс {coin.code} не задан.", keyboards.currencies())]
        draft = new_draft()
        draft["asset"] = coin.code
        draft["network"] = coin.network
        draft["precision"] = coin.precision
        await self._set(user, ENTER_AMOUNT, draft)
        low, high = self._crypto_limits(draft)
        return [
            self._out(
                user,
                texts.amount_prompt(
                    coin.code,
                    coin.network,
                    self.settings.rub_min,
                    self.settings.rub_max,
                    low,
                    high,
                    coin.precision,
                ),
                keyboards.calc_button(),
            )
        ]

    async def _calc(self, user: User) -> list[OutMessage]:
        draft = user.draft
        if not draft.get("asset"):
            return [self._out(user, texts.idle_text(), menu=True)]
        low, high = self._crypto_limits(draft)
        rate = self.settings.rates[draft["asset"]]
        return [
            self._out(
                user,
                texts.calc_text(
                    draft["asset"],
                    draft["network"],
                    rate,
                    self.settings.rub_min,
                    self.settings.rub_max,
                    low,
                    high,
                    int(draft["precision"]),
                ),
                keyboards.calc_button(),
            )
        ]

    async def _accept_amount(self, user: User, kind: str) -> list[OutMessage]:
        draft = user.draft
        raw = parse_amount(str(draft.get("raw_amount") or ""))
        if raw is None or not draft.get("asset"):
            return [self._out(user, texts.idle_text(), menu=True)]
        rate = self.settings.rates[draft["asset"]]
        try:
            crypto, pay = quote_buy(rate, kind, raw, int(draft["precision"]))
        except ValueError:
            return [self._out(user, self._bad_amount(draft), keyboards.calc_button())]
        if pay < self.settings.rub_min or pay > self.settings.rub_max:
            return [self._out(user, self._bad_amount(draft), keyboards.calc_button())]
        draft["crypto_amount"] = format_crypto(crypto, int(draft["precision"]))
        draft["quote_amount"] = str(pay)
        draft["rate"] = str(rate)
        await self._set(user, ENTER_WALLET, draft)
        return [
            self._out(
                user,
                texts.wallet_text(draft["asset"], draft["network"], crypto, int(draft["precision"])),
            )
        ]

    async def _take_wallet(self, user: User, wallet: str) -> list[OutMessage]:
        draft = user.draft
        address = wallet.strip()
        if not wallet_ok(address, draft.get("network") or ""):
            return [self._out(user, texts.bad_wallet_text(asset_label(draft["asset"], draft["network"])))]
        draft["wallet"] = address
        listed = await self.providers.available_methods(
            amount=Decimal(draft["quote_amount"]),
            currency="RUB",
            asset=draft["asset"],
            network=draft["network"],
        )
        if not listed.offers:
            await self._set(user, ENTER_AMOUNT, draft)
            return [self._out(user, texts.no_methods_text(), keyboards.operator(self.settings))]
        draft["offers"] = [offer.as_dict() for offer in listed.offers]
        draft["method_index"] = None
        draft["bank"] = None
        await self._set(user, CHOOSE_METHOD, draft)
        return [self._out(user, texts.methods_text(draft["offers"], listed.hidden_count), keyboards.methods(draft["offers"]))]

    async def _choose_method(self, user: User, index: int) -> list[OutMessage]:
        if user.step != CHOOSE_METHOD:
            return [self._out(user, texts.idle_text(), menu=True)]
        offers = user.draft.get("offers") or []
        if index < 0 or index >= len(offers):
            return [self._out(user, texts.methods_text(offers, 0), keyboards.methods(offers))]
        user.draft["method_index"] = index
        user.draft["bank"] = None
        banks = offers[index].get("banks") or []
        if banks:
            await self._set(user, CHOOSE_BANK, user.draft)
            return [self._out(user, "Выберите банк для оплаты:", keyboards.banks(banks))]
        await self._set(user, CONFIRM, user.draft)
        return self._confirm_view(user)

    async def _choose_bank(self, user: User, index: int) -> list[OutMessage]:
        if user.step != CHOOSE_BANK:
            return [self._out(user, texts.idle_text(), menu=True)]
        offers = user.draft.get("offers") or []
        method_index = user.draft.get("method_index")
        if method_index is None or method_index >= len(offers):
            return [self._out(user, texts.idle_text(), menu=True)]
        banks = offers[method_index].get("banks") or []
        if index < 0 or index >= len(banks):
            return [self._out(user, "Выберите банк для оплаты:", keyboards.banks(banks))]
        user.draft["bank"] = banks[index]
        await self._set(user, CONFIRM, user.draft)
        return self._confirm_view(user)

    async def _toggle_bonus(self, user: User) -> list[OutMessage]:
        if user.step != CONFIRM:
            return [self._out(user, texts.idle_text(), menu=True)]
        user.draft["use_bonuses"] = not bool(user.draft.get("use_bonuses"))
        await self._set(user, CONFIRM, user.draft)
        return self._confirm_view(user)

    def _confirm_view(self, user: User) -> list[OutMessage]:
        quote = Decimal(user.draft["quote_amount"])
        bonus = self._bonus_amount(user, quote)
        payable = quote - bonus
        return [
            self._out(
                user,
                texts.confirm_text(user.draft, bonus, payable),
                keyboards.confirm(bool(user.draft.get("use_bonuses"))),
            )
        ]

    async def _confirm(self, user: User, now: datetime) -> list[OutMessage]:
        if user.step != CONFIRM:
            order = await self.db.active_order(user.tg_id)
            if order is not None:
                return self._order_view(user, order)
            return [self._out(user, texts.idle_text(), menu=True)]
        draft = user.draft
        offers = draft.get("offers") or []
        index = draft.get("method_index")
        if index is None or index >= len(offers):
            return [self._out(user, texts.idle_text(), menu=True)]
        offer = MethodOffer.from_dict(offers[index])
        fresh = await self.db.get_user(user.tg_id) or user
        quote = Decimal(draft["quote_amount"])
        bonus = self._bonus_amount(fresh, quote) if draft.get("use_bonuses") else Decimal("0.00")
        payable = (quote - bonus).quantize(RUB_QUANT)
        if payable > 0 and not (offer.min_amount <= payable <= offer.max_amount):
            return [self._out(user, texts.bonus_out_of_limit_text()), *self._confirm_view(fresh)]
        method_title = f"Оплата с {draft['bank']}" if draft.get("bank") else offer.title
        order = await self.db.create_order(
            {
                "user_id": user.tg_id,
                "side": "buy",
                "asset": draft["asset"],
                "network": draft["network"],
                "crypto_amount": draft["crypto_amount"],
                "quote_amount": str(quote),
                "pay_amount": str(payable),
                "original_pay_amount": str(payable),
                "rate": draft["rate"],
                "wallet": draft["wallet"],
                "method_code": offer.code,
                "method_title": method_title,
                "method_kind": offer.kind,
                "provider_code": offer.provider_code if payable > 0 else None,
                "upstream_method": offer.upstream_method,
                "bank": draft.get("bank"),
                "bonus_used": str(bonus),
                "status": "user_paid" if payable == 0 else "matching",
            },
            now,
        )
        await self._set(user, IDLE if payable == 0 else ORDER, {})
        if payable == 0:
            return await self._settle(user, order, now)
        user_after = await self.db.get_user(user.tg_id) or user
        deal = DealContext(
            merchant_order_id=order.merchant_order_id,
            user_id=user.tg_id,
            username=user.username,
            asset=order.asset,
            network=order.network,
            crypto_amount=order.crypto_amount,
            pay_amount=payable,
            pay_currency="RUB",
            wallet=order.wallet,
            method=offer,
            bank=draft.get("bank"),
        )
        try:
            requisite = await self.providers.get(offer.provider_code).issue(deal)
        except RequisiteNotReady as exc:
            log.info("requisite not ready for %s: %s", order.merchant_order_id, exc)
            return [self._out(user_after, texts.matching_text(order), keyboards.cancel_only())]
        except ProviderError as exc:
            log.warning("provider issue failed for %s: %s", order.merchant_order_id, exc)
            note = texts.matching_text(order) + "\n\nРеквизиты пока не поступили. Заявку можно отменить и создать новую."
            return [self._out(user_after, note, keyboards.cancel_only())]
        except Exception:
            log.exception("provider issue crashed for %s", order.merchant_order_id)
            note = texts.matching_text(order) + "\n\nРеквизиты пока не поступили. Заявку можно отменить и создать новую."
            return [self._out(user_after, note, keyboards.cancel_only())]
        updated = await self._save_requisite(order, requisite, now)
        await self._set(user_after, ORDER, {})
        return [
            self._out(user_after, texts.matching_text(updated), keyboards.cancel_only()),
            self._out(user_after, texts.payment_text(updated, self.settings), keyboards.payment_actions(), image_key="payment"),
            *self._admin(texts.admin_requisite_text(updated, user.username)),
        ]

    async def _ask_cancel(self, user: User) -> list[OutMessage]:
        order = await self.db.active_order(user.tg_id)
        if order is None:
            return [self._out(user, texts.idle_text(), menu=True)]
        await self._set(user, CANCEL_REASON, {"order_id": order.id})
        return [self._out(user, texts.cancel_question_text(), keyboards.cancel_reasons())]

    async def _cancel(self, user: User, reason_code: str, now: datetime) -> list[OutMessage]:
        known = dict(texts.CANCEL_REASONS)
        if reason_code not in known:
            return [self._out(user, texts.cancel_question_text(), keyboards.cancel_reasons())]
        order = await self.db.active_order(user.tg_id)
        if order is None:
            await self._set(user, IDLE, {})
            return [self._out(user, texts.idle_text(), menu=True)]
        if order.provider_code:
            try:
                await self.providers.get(order.provider_code).cancel(
                    merchant_order_id=order.merchant_order_id,
                    provider_order_id=order.provider_order_id,
                )
            except Exception:
                log.exception("provider cancel failed for %s", order.merchant_order_id)
        await self._refund(order, now)
        order = await self.db.update_order(order.id, now, status="cancelled", cancel_reason=known[reason_code])
        draft = new_draft()
        await self._set(user, CHOOSE_CUR, draft)
        return [
            self._out(user, texts.cancelled_text(order), keyboards.currencies()),
        ]

    async def _mark_paid(self, user: User, now: datetime) -> list[OutMessage]:
        order = await self.db.active_order(user.tg_id)
        if order is None or order.status != "awaiting_payment":
            if order is not None and order.status == "matching":
                return [self._out(user, "Реквизиты ещё не выданы. Дождитесь их или отмените заявку.", keyboards.cancel_only())]
            return [self._out(user, texts.idle_text(), menu=True)]
        order = await self.db.update_order(order.id, now, status="user_paid")
        notified = True
        if order.provider_code:
            try:
                await self.providers.get(order.provider_code).mark_user_paid(
                    merchant_order_id=order.merchant_order_id,
                    provider_order_id=order.provider_order_id,
                )
            except Exception:
                log.exception("mark paid failed for %s", order.merchant_order_id)
                notified = False
        await self._set(user, ORDER, {})
        return [
            self._out(user, texts.user_paid_text(order, notified)),
            *self._admin(texts.admin_user_paid_text(order)),
        ]

    async def _back(self, user: User) -> list[OutMessage]:
        if user.step == CANCEL_REASON:
            await self._set(user, ORDER, {})
            order = await self.db.active_order(user.tg_id)
            if order is None:
                return [self._out(user, texts.idle_text(), menu=True)]
            return self._order_view(user, order)
        if user.step == CHOOSE_BANK:
            await self._set(user, CHOOSE_METHOD, user.draft)
            offers = user.draft.get("offers") or []
            return [self._out(user, texts.methods_text(offers, 0), keyboards.methods(offers))]
        if user.step == CHOOSE_METHOD:
            await self._set(user, ENTER_WALLET, user.draft)
            crypto = Decimal(user.draft["crypto_amount"])
            return [self._out(user, texts.wallet_text(user.draft["asset"], user.draft["network"], crypto, int(user.draft["precision"])))]
        if user.step == CONFIRM:
            banks = []
            offers = user.draft.get("offers") or []
            index = user.draft.get("method_index")
            if index is not None and index < len(offers):
                banks = offers[index].get("banks") or []
            if banks:
                await self._set(user, CHOOSE_BANK, user.draft)
                return [self._out(user, "Выберите банк для оплаты:", keyboards.banks(banks))]
            await self._set(user, CHOOSE_METHOD, user.draft)
            return [self._out(user, texts.methods_text(offers, 0), keyboards.methods(offers))]
        return [self._out(user, texts.idle_text(), menu=True)]

    async def _admin_sent(self, user: User, text: str, now: datetime) -> list[OutMessage]:
        if user.tg_id not in self.settings.admin_ids:
            return [self._out(user, texts.idle_text(), menu=True)]
        parts = text.split()
        if len(parts) != 3:
            return [self._out(user, "Формат: /sent <номер заявки> <txid>")]
        try:
            public_no = int(parts[1])
        except ValueError:
            return [self._out(user, "Номер заявки должен быть числом.")]
        order = await self.db.get_by_public_no(public_no)
        if order is None:
            return [self._out(user, "Заявка не найдена.")]
        if order.status not in {"payout_queued", "sending"}:
            return [self._out(user, f"Заявка №{order.public_no} в статусе «{texts.STATUS_LABELS.get(order.status, order.status)}».")]
        txid = parts[2]
        raw = dict(order.raw)
        raw["txid"] = txid
        order = await self.db.update_order(
            order.id,
            now,
            status="completed",
            txid=txid,
            raw_json=json.dumps(raw, ensure_ascii=False),
        )
        buyer = await self.db.get_user(order.user_id)
        messages = []
        if buyer is not None:
            messages.append(self._out(buyer, texts.payout_done_text(order, txid)))
        messages.append(self._out(user, f"Заявка №{order.public_no} отмечена исполненной."))
        return messages

    async def _admin_retry_payout(self, user: User, text: str, now: datetime) -> list[OutMessage]:
        if user.tg_id not in self.settings.admin_ids:
            return [self._out(user, texts.idle_text(), menu=True)]
        parts = text.split()
        if len(parts) != 2:
            return [self._out(user, "Формат: /payout <номер заявки>")]
        try:
            public_no = int(parts[1])
        except ValueError:
            return [self._out(user, "Номер заявки должен быть числом.")]
        order = await self.db.get_by_public_no(public_no)
        if order is None:
            return [self._out(user, "Заявка не найдена.")]
        if not self.settlement.automatic:
            return [self._out(user, "Автоотправка выключена. Закройте заявку командой /sent.")]
        if order.status == "sending":
            return [self._out(user, f"Заявка №{order.public_no} уже отправляется. Если хеша нет, проверьте кошелёк и закройте её через /sent.")]
        if order.status != "payout_queued":
            return [self._out(user, f"Заявка №{order.public_no} в статусе «{texts.STATUS_LABELS.get(order.status, order.status)}».")]
        buyer = await self.db.get_user(order.user_id)
        if buyer is None:
            return [self._out(user, "Клиент заявки не найден.")]
        order = await self.db.update_order(order.id, now, status="sending")
        result = await self._send_payout(order)
        messages = await self._apply_send_result(buyer, order, result, now)
        messages.append(self._out(user, f"Повтор отправки заявки №{order.public_no}: {result.state}."))
        return messages

    async def _settle(self, user: User, order: Order, now: datetime) -> list[OutMessage]:
        if order.status in {"completed", "sending", "payout_queued"}:
            return []
        await self._credit_referral(order, user, now)
        if not self.settlement.automatic:
            queued = await self.db.update_order(order.id, now, status="payout_queued")
            await self._set(user, IDLE, {})
            return [
                self._out(user, texts.provider_paid_text(queued)),
                *self._admin(texts.admin_paid_text(queued)),
            ]
        sending = await self.db.update_order(order.id, now, status="sending")
        result = await self._send_payout(sending)
        return await self._apply_send_result(user, sending, result, now)

    async def _send_payout(self, order: Order) -> PayoutResult:
        request = PayoutRequest(
            idempotency_key=order.merchant_order_id,
            order_no=order.public_no,
            asset=order.asset,
            network=order.network,
            amount=order.crypto_amount,
            to_address=order.wallet,
        )
        try:
            return await self.settlement.send(request)
        except Exception as exc:
            log.exception("payout send crashed for %s", order.merchant_order_id)
            return PayoutResult(state="failed", error=str(exc))

    async def _apply_send_result(self, user: User, order: Order, result: PayoutResult, now: datetime) -> list[OutMessage]:
        await self._set(user, IDLE, {})
        if result.state == "broadcast" and result.txid:
            done = await self._mark_payout_sent(order, result.txid, now)
            return [
                self._out(user, texts.payout_done_text(done, result.txid)),
                *self._admin(texts.admin_paid_text(done) + f"\nTx: {result.txid}"),
            ]
        if result.state == "pending":
            raw = dict(order.raw)
            if result.payout_id:
                raw["payout_id"] = result.payout_id
            pending = await self.db.update_order(order.id, now, status="sending", raw_json=json.dumps(raw, ensure_ascii=False))
            return [
                self._out(user, texts.payout_pending_text(pending)),
                *self._admin(texts.admin_paid_text(pending)),
            ]
        error = result.error or "unknown payout error"
        raw = dict(order.raw)
        raw["payout_error"] = error
        queued = await self.db.update_order(order.id, now, status="payout_queued", raw_json=json.dumps(raw, ensure_ascii=False))
        return [
            self._out(user, texts.payout_failed_text(queued)),
            *self._admin(texts.admin_payout_failed_text(queued, error)),
        ]

    async def _apply_payout_update(self, user: User, order: Order, update: PayoutUpdate) -> list[OutMessage]:
        texts.bind(self.settings)
        now = self.now()
        if order.status == "completed":
            return []
        if update.type == "sent" and update.txid:
            done = await self._mark_payout_sent(order, update.txid, now)
            await self._set(user, IDLE, {})
            return [
                self._out(user, texts.payout_done_text(done, update.txid)),
                *self._admin(texts.admin_paid_text(done) + f"\nTx: {update.txid}"),
            ]
        if update.type == "failed" and order.status != "completed":
            error = update.error or "treasury failed"
            raw = dict(order.raw)
            raw["payout_error"] = error
            queued = await self.db.update_order(order.id, now, status="payout_queued", raw_json=json.dumps(raw, ensure_ascii=False))
            await self._set(user, IDLE, {})
            return [
                self._out(user, texts.payout_failed_text(queued)),
                *self._admin(texts.admin_payout_failed_text(queued, error)),
            ]
        return []

    async def _mark_payout_sent(self, order: Order, txid: str, now: datetime) -> Order:
        raw = dict(order.raw)
        raw["txid"] = txid
        raw.pop("payout_error", None)
        return await self.db.update_order(
            order.id,
            now,
            status="completed",
            txid=txid,
            raw_json=json.dumps(raw, ensure_ascii=False),
        )

    async def _apply_to_order(self, user: User, order: Order, event: ProviderEvent) -> list[OutMessage]:
        texts.bind(self.settings)
        now = self.now()
        if event.type == "noop":
            return []
        if event.type == "requisite" and event.requisite is not None:
            if order.status != "matching":
                return []
            updated = await self._save_requisite(order, event.requisite, now)
            await self._set(user, ORDER, {})
            return [
                self._out(user, texts.payment_text(updated, self.settings), keyboards.payment_actions(), image_key="payment"),
                *self._admin(texts.admin_requisite_text(updated, user.username)),
            ]
        if event.type == "paid":
            if order.status in {"cancelled", "expired", "failed"}:
                return [
                    self._out(user, texts.late_payment_text(order)),
                    *self._admin(texts.late_payment_text(order)),
                ]
            if order.status in {"completed", "sending", "payout_queued"}:
                return []
            if event.amount is not None and event.amount != order.pay_amount:
                order = await self.db.update_order(order.id, now, pay_amount=str(event.amount))
            return await self._settle(user, order, now)
        if event.type in {"failed", "expired"}:
            if order.status not in ACTIVE_STATUSES:
                return []
            await self._refund(order, now)
            status = "expired" if event.type == "expired" else "failed"
            order = await self.db.update_order(order.id, now, status=status)
            await self._set(user, IDLE, {})
            text = texts.expired_text(order) if status == "expired" else texts.failed_text(order)
            return [self._out(user, text, menu=True)]
        return []

    async def _save_requisite(self, order: Order, requisite: Requisite, now: datetime) -> Order:
        expires = requisite.expires_at or (now + timedelta(minutes=self.settings.payment_ttl_minutes))
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        original = order.original_pay_amount
        pay = requisite.pay_amount if requisite.pay_amount > 0 else order.pay_amount
        return await self.db.update_order(
            order.id,
            now,
            status="awaiting_payment",
            provider_order_id=requisite.provider_order_id or order.provider_order_id,
            bank=requisite.bank or order.bank,
            recipient=requisite.recipient,
            card_number=requisite.card_number,
            phone=requisite.phone,
            account=requisite.account,
            qr_url=requisite.qr_url,
            payment_url=requisite.payment_url,
            requisite_method_title=requisite.method_title,
            pay_amount=str(pay),
            original_pay_amount=str(original),
            expires_at=iso(expires),
            raw_json=json.dumps(requisite.raw, ensure_ascii=False, default=str),
        )

    async def _expire_if_needed(self, user: User, now: datetime) -> list[OutMessage]:
        order = await self.db.active_order(user.tg_id)
        if order is None or order.status not in {"matching", "awaiting_payment"} or not order.expires_at:
            return []
        expires = datetime.fromisoformat(order.expires_at)
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if now < expires:
            return []
        await self._refund(order, now)
        order = await self.db.update_order(order.id, now, status="expired")
        if user.step in {ORDER, CANCEL_REASON}:
            await self._set(user, IDLE, {})
        return [self._out(user, texts.expired_text(order), menu=True)]

    async def _refund(self, order: Order, now: datetime) -> None:
        if order.bonus_used > 0 and not order.bonus_refunded:
            await self.db.add_bonus(order.user_id, order.bonus_used)
            await self.db.update_order(order.id, now, bonus_refunded=1)

    async def _credit_referral(self, order: Order, user: User, now: datetime) -> None:
        fresh_order = await self.db.get_order(order.id) or order
        if fresh_order.referral_credited or not user.referrer_id:
            if not fresh_order.referral_credited and not user.referrer_id:
                await self.db.update_order(order.id, now, referral_credited=1)
            return
        commission = included_commission(fresh_order.quote_amount, self.settings.commission_percent)
        bonus = percent_of(commission, self.settings.referral_percent)
        if bonus > 0:
            await self.db.add_bonus(user.referrer_id, bonus)
        await self.db.update_order(order.id, now, referral_credited=1)

    async def _capture_referrer(self, user: User, payload: str) -> None:
        if not payload.isdigit():
            return
        referrer_id = int(payload)
        if referrer_id == user.tg_id or user.referrer_id:
            return
        if not await self.db.user_exists(referrer_id):
            return
        await self.db.set_referrer(user.tg_id, referrer_id)

    async def _find_order(self, provider_code: str, event: ProviderEvent) -> Order | None:
        if event.merchant_order_id:
            order = await self.db.get_by_merchant_order_id(event.merchant_order_id)
            if order is not None:
                return order
        if event.provider_order_id:
            return await self.db.get_by_provider_order(provider_code, event.provider_order_id)
        return None

    def _order_view(self, user: User, order: Order | None) -> list[OutMessage]:
        if order is None:
            return []
        if order.status == "matching":
            return [self._out(user, texts.matching_text(order), keyboards.cancel_only())]
        if order.status == "awaiting_payment":
            return [self._out(user, texts.payment_text(order, self.settings), keyboards.payment_actions(), image_key="payment")]
        if order.status == "user_paid":
            return [self._out(user, texts.payment_text(order, self.settings), keyboards.cancel_only(), image_key="payment")]
        return []

    def _bonus_amount(self, user: User, quote: Decimal) -> Decimal:
        if not user.draft.get("use_bonuses"):
            return Decimal("0.00")
        return min(user.bonus_balance, quote).quantize(RUB_QUANT, rounding=ROUND_DOWN)

    def _crypto_limits(self, draft: dict):
        rate = self.settings.rates[draft["asset"]]
        return crypto_bounds(self.settings.rub_min, self.settings.rub_max, rate, int(draft["precision"]))

    def _range_flags(self, draft: dict, amount: Decimal) -> tuple[bool, bool, Decimal, Decimal]:
        low, high = self._crypto_limits(draft)
        rub_ok = self.settings.rub_min <= amount <= self.settings.rub_max
        crypto_ok = low <= amount <= high
        return rub_ok, crypto_ok, low, high

    def _bad_amount(self, draft: dict) -> str:
        low, high = self._crypto_limits(draft)
        return texts.bad_amount_text(
            draft["asset"],
            draft["network"],
            self.settings.rub_min,
            self.settings.rub_max,
            low,
            high,
            int(draft["precision"]),
        )

    async def _set(self, user: User, step: str, draft: dict) -> None:
        await self.db.save_user_state(user.tg_id, step, draft)
        user.step = step
        user.draft = draft

    def _out(self, user: User, text: str, inline=None, menu: bool = False, image_key: str | None = None) -> OutMessage:
        image = None
        if image_key:
            image = (getattr(self.settings, "images", None) or {}).get(image_key) or None
        return OutMessage(chat_id=user.chat_id, text=text, inline=inline, show_menu=menu, image=image)

    def _admin(self, text: str) -> list[OutMessage]:
        return [OutMessage(chat_id=admin_id, text=text) for admin_id in self.settings.admin_ids]


def asyncio_lock_type():
    import asyncio

    return asyncio.Lock


def format_amount_button(amount: Decimal) -> str:
    text = format(amount, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text
