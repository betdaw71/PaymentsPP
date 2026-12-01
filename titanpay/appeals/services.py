from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError as DRFValidationError

from appeals.id_resolve import is_followup_chatter, resolve_pay_in_from_message
from appeals.models import (
    AppealCounterparty,
    AppealCounterpartyRole,
    AppealTelegramChat,
    PayInAppeal,
    PayInAppealSource,
    PayInAppealStatus,
)
from appeals.provider_privacy import (
    extract_pdf_text,
    is_merchant_ticket_file,
    provider_safe_caption,
    provider_safe_filename,
)
from appeals.receipt_url import download_receipt_from_text, find_receipt_urls
from payments.psp_payin import _psp_provider_for_trader, psp_external_reference
from payments.utils import upload_receipt_storage

logger = logging.getLogger(__name__)


@dataclass
class AppealProcessResult:
    ok: bool
    message: str
    recognized: bool = False
    outcome: str = "rejected"  # success | rejected | partial | pending | await_receipt


def _reject(message: str, *, recognized: bool = False) -> AppealProcessResult:
    return AppealProcessResult(ok=False, message=message, recognized=recognized, outcome="rejected")


def _success(message: str, *, recognized: bool = True) -> AppealProcessResult:
    return AppealProcessResult(ok=True, message=message, recognized=recognized, outcome="success")


def _partial(message: str, *, recognized: bool = True) -> AppealProcessResult:
    return AppealProcessResult(ok=True, message=message, recognized=recognized, outcome="partial")


def _pending(message: str, *, recognized: bool = True) -> AppealProcessResult:
    return AppealProcessResult(ok=True, message=message, recognized=recognized, outcome="pending")


def _await_receipt(message: str, *, recognized: bool = True) -> AppealProcessResult:
    return AppealProcessResult(ok=False, message=message, recognized=recognized, outcome="await_receipt")


def _await_id(message: str = "", *, recognized: bool = True) -> AppealProcessResult:
    """Receipt is present but ID is missing — bot should wait for a caption edit (Pandapay)."""
    return AppealProcessResult(ok=False, message=message, recognized=recognized, outcome="await_id")


def _duplicate(message: str = "Апелляция уже существует.") -> AppealProcessResult:
    return AppealProcessResult(ok=False, message=message, recognized=True, outcome="duplicate")


def _skip() -> AppealProcessResult:
    return AppealProcessResult(ok=False, message="", recognized=False, outcome="skip")


def _alert_appeal_not_forwarded(
    *,
    reason: str,
    pay_in_id: str = "",
    appeal_id: str = "",
    chat_id: int | None = None,
    message_id: int | None = None,
    extra: str = "",
) -> None:
    """Notify admin bot when an appeal did not reach the provider chat."""
    try:
        from payments.admin_alerts import notify_with_cooldown

        lines = [
            "🐛 Баг апелляций: апелляция НЕ переслана провайдеру",
            f"reason: {reason}",
        ]
        if pay_in_id:
            lines.append(f"pay_in: {pay_in_id}")
        if appeal_id:
            lines.append(f"appeal: {appeal_id}")
        if chat_id is not None:
            lines.append(f"src_chat: {chat_id}")
        if message_id is not None:
            lines.append(f"src_msg: {message_id}")
        if extra:
            lines.append(extra[:400])
        key = f"appeal_not_fwd:{(pay_in_id or appeal_id or str(chat_id) or 'x')}:{reason[:48]}"
        notify_with_cooldown(key, "\n".join(lines), cooldown_sec=300)
    except Exception:
        logger.exception(
            "admin alert for unforwarded appeal failed pay_in=%s appeal=%s",
            pay_in_id,
            appeal_id,
        )


ID_NOT_RECOGNIZED = "Апелляция не принята: ID не распознан."
APPEAL_ALREADY_EXISTS = "Апелляция уже существует."
NEED_RECEIPT = "Пришлите чек (фото или файл) вместе с ID заявки."
AWAIT_ID_EDIT = "Жду ID в этом сообщении (можно отредактировать подпись)."


def chat_role_for_telegram(chat_id: int) -> str:
    """merchant | provider | unknown — for the appeal bot inbound filter."""
    chat = get_chat_counterparty(chat_id)
    if chat is None:
        return "unknown"
    return chat.counterparty.role or "unknown"


def get_chat_counterparty(chat_id: int) -> AppealTelegramChat | None:
    return (
        AppealTelegramChat.objects.filter(telegram_chat_id=chat_id, is_active=True)
        .select_related("counterparty", "counterparty__merchant")
        .first()
    )


def init_telegram_chat(
    *,
    counterparty_id: str,
    chat_id: int,
    title: str = "",
    registered_by_username: str = "",
) -> tuple[bool, str]:
    try:
        counterparty = AppealCounterparty.objects.get(id=counterparty_id, is_active=True)
    except AppealCounterparty.DoesNotExist:
        return False, "Чат не зарегистрирован."

    chat, created = AppealTelegramChat.objects.update_or_create(
        telegram_chat_id=chat_id,
        defaults={
            "counterparty": counterparty,
            "title": title or "",
            "registered_by_username": registered_by_username or "",
            "is_active": True,
        },
    )
    if created:
        return True, "Чат зарегистрирован."
    return True, "Чат обновлён."


def _trader_for_order(order):
    if not order or not order.payment_details_id:
        return None
    details = order.payment_details
    if not details or not details.group_id:
        return None
    return details.group.trader


def _trader_username_for_pay_in(pay_in) -> str:
    trader = _trader_for_order(pay_in.order)
    if not trader or not getattr(trader, "user", None):
        return ""
    return trader.user.username or ""


def _psp_provider_for_pay_in(pay_in) -> str:
    trader = _trader_for_order(pay_in.order)
    if not trader:
        return ""
    provider_key, _ = _psp_provider_for_trader(trader)
    return provider_key or ""


def _provider_chat(*, psp_provider: str, trader_username: str = "") -> AppealTelegramChat | None:
    if psp_provider:
        chat = (
            AppealTelegramChat.objects.filter(
                is_active=True,
                counterparty__role=AppealCounterpartyRole.PROVIDER,
                counterparty__psp_provider=psp_provider,
                counterparty__is_active=True,
            )
            .select_related("counterparty")
            .first()
        )
        if chat:
            return chat

    if trader_username:
        return (
            AppealTelegramChat.objects.filter(
                is_active=True,
                counterparty__role=AppealCounterpartyRole.PROVIDER,
                counterparty__trader_username=trader_username,
                counterparty__is_active=True,
            )
            .select_related("counterparty")
            .first()
        )
    return None


def _provider_caption(*, pay_in, psp_provider: str, provider_external_id: str) -> str:
    if psp_provider == "payplat":
        # PayPlat сверяет апелляции по shop_internal_id (= id PayIn)
        return str(pay_in.id)
    if provider_external_id:
        return provider_external_id
    order = getattr(pay_in, "order", None)
    order_id = getattr(order, "id", None) if order is not None else None
    if order_id:
        # Живой трейдер ищет заявку в ЛК по id InOrder.
        return str(order_id)
    return str(pay_in.id)


def _upload_receipt(file_bytes: bytes, pay_in_id: str, filename: str) -> str:
    ext = "jpg"
    if filename and "." in filename:
        ext = filename.rsplit(".", 1)[-1].lower()[:8] or "jpg"
    short_id = str(pay_in_id).replace("-", "")[:12]
    object_name = f"appeals/{short_id}-{uuid.uuid4().hex[:10]}.{ext}"
    return upload_receipt_storage(BytesIO(file_bytes), object_name)


_ARBITRAGE_FROM_RELEASED = {
    "Cancelled",
    "Expired",
    "Cancelled by support",
    "Cancelled by trader",
}
_ARBITRAGE_STILL_OPEN = {"Money sent by user", "New"}
_ARBITRAGE_LEAVE = {"Arbitrage", "Completed", "Recalculation", "Cannot process"}
_FUND_ERRORS = (ValidationError, DRFValidationError)


def _save_order_pic(order, receipt_url: str) -> None:
    if not order or not receipt_url:
        return
    limit = order._meta.get_field("pic").max_length or 500
    if len(receipt_url) > limit:
        logger.warning(
            "appeal receipt url longer than order.pic (%s > %s) order=%s",
            len(receipt_url),
            limit,
            order.id,
        )
        return
    order.pic = receipt_url
    order.save(update_fields=["pic"])


def _freeze_need(order) -> Decimal:
    from payments.psp_payin import psp_order_usd_ledger_amount

    value = psp_order_usd_ledger_amount(order)
    if value <= 0:
        value = order.usd_amount or Decimal("0")
    return Decimal(value).quantize(Decimal("0.01"))


def cover_appeal_freeze_from_insurance(order) -> Decimal:
    """Top up a trader's working balance from the team insurance before an appeal freeze.

    Used by the appeal bot and by support arbitrage in the cabinet. Insurance may go negative.
    """
    return _cover_freeze_from_insurance(order, _freeze_need(order))


def _cover_freeze_from_insurance(order, need: Decimal) -> Decimal:
    """Move the freeze shortfall onto the trader working balance and debit the team insurance.

    The insurance ledger may go negative: the appeal must still freeze and enter Arbitrage.
    Balance type=3 is the blockchain source used for the same insurance top-up on manual completes.
    """
    from basics.models import Balance, TraderTeam
    from trade.models import Transaction, TransactionType

    details = order.payment_details
    trader = None if details is None or details.group_id is None else details.group.trader
    if trader is None or trader.balance_usdt_id is None or trader.team_id is None:
        return Decimal("0")
    if need <= 0:
        return Decimal("0")

    working = Balance.objects.select_for_update().get(pk=trader.balance_usdt_id)
    shortfall = (need - Decimal(working.amount)).quantize(Decimal("0.01"))
    if shortfall <= 0:
        return Decimal("0")

    chain = Balance.objects.select_for_update().filter(type=3).first()
    if chain is None:
        logger.warning("appeal insurance cover skipped: no blockchain balance order=%s", order.id)
        return Decimal("0")

    team = TraderTeam.objects.select_for_update().get(pk=trader.team_id)
    Transaction.create(
        _from=chain,
        _to=working,
        value=shortfall,
        _transaction_type=TransactionType.objects.filter(name="Deposit").first(),
        _linked_in_order=order,
        _comment="Insurance deposit cover for appeal arbitrage",
    )
    team.insurance_deposit = (Decimal(team.insurance_deposit or 0) - shortfall).quantize(Decimal("0.01"))
    team.save(update_fields=["insurance_deposit"])
    logger.info(
        "appeal insurance cover order=%s amount=%s insurance_left=%s",
        order.id,
        shortfall,
        team.insurance_deposit,
    )
    return shortfall


def _set_arbitrage_status(order, comment: str) -> None:
    from trade.models import InOrderStatus, InOrderStatusChange, arbitrage_block_payment_group

    status = InOrderStatus.objects.get(name="Arbitrage")
    order.arbitrage_comment = (comment or "")[:63]
    arbitrage_block_payment_group(order)
    order.status = status
    if order.payment_details_id:
        order.payment_details.save()
    order.updated_date = timezone.now()
    order.save()
    InOrderStatusChange.create(order=order, status=status)


def _arbitrage_limit_reached(order) -> bool:
    from titanpay.settings import ARBITRAGE_LIMIT
    from trade.models import InOrderStatus, InOrderStatusChange

    status = InOrderStatus.objects.filter(name="Arbitrage").first()
    if status is None:
        return False
    return InOrderStatusChange.objects.filter(status=status, order=order).count() >= ARBITRAGE_LIMIT


def _try_order_arbitrage(order) -> None:
    """Move the order to Arbitrage for an appeal.

    Must never raise into process_merchant_appeal_message and must never poison
    the outer ``@transaction.atomic``: a DB error (Not enough funds, wrong
    status, …) caught without a savepoint leaves the connection unusable, so
    ``PayInAppeal.objects.create`` then 500's with «внутренняя ошибка» and Mel
    Transaction Bot stays on «Создан» / 👎.
    """
    if order is None or order.status_id is None or order.payment_details_id is None:
        return
    try:
        status_name = order.status.name
        if status_name in _ARBITRAGE_LEAVE:
            return
        if _arbitrage_limit_reached(order):
            logger.warning("appeal arbitrage limit reached order=%s; status only", order.id)
            try:
                with transaction.atomic():
                    _set_arbitrage_status(order, "Arbitrage called by client")
            except Exception:
                logger.exception("appeal limit status-only failed order=%s", order.id)
            return
        if status_name in _ARBITRAGE_STILL_OPEN:
            # Funds were frozen when the order was issued. Do not freeze a second time.
            try:
                with transaction.atomic():
                    order.arbitrage_expired()
            except Exception:
                logger.exception("appeal open-order arbitrage failed order=%s", order.id)
                try:
                    with transaction.atomic():
                        _set_arbitrage_status(order, "Arbitrage due to inactivity")
                except Exception:
                    logger.exception(
                        "appeal could not force open-order Arbitrage order=%s",
                        getattr(order, "id", None),
                    )
            return

        # Nested savepoints: failed cover / freeze must not poison outer appeal atomic.
        try:
            with transaction.atomic():
                cover_appeal_freeze_from_insurance(order)
        except Exception:
            logger.exception("appeal insurance cover failed order=%s", order.id)

        try:
            with transaction.atomic():
                if status_name in _ARBITRAGE_FROM_RELEASED:
                    order.arbitrage()
                else:
                    order.freeze("Arbitrage")
                    _set_arbitrage_status(order, "Arbitrage called by client")
        except Exception:
            logger.exception(
                "appeal arbitrage freeze failed order=%s status=%s; setting Arbitrage anyway",
                order.id,
                status_name,
            )
            try:
                with transaction.atomic():
                    _set_arbitrage_status(order, "Arbitrage called by client")
            except Exception:
                logger.exception(
                    "appeal could not force Arbitrage status order=%s",
                    getattr(order, "id", None),
                )
    except Exception:
        logger.exception(
            "appeal arbitrage unexpected failure order=%s; appeal will still be created",
            getattr(order, "id", None),
        )


def _psp_meta_for_pay_in(pay_in):
    ext = psp_external_reference(pay_in) or {}
    psp_provider = ext.get("psp_provider") or _psp_provider_for_pay_in(pay_in)
    trader_username = _trader_username_for_pay_in(pay_in)
    provider_external_id = ext.get("psp_provider_order_id") or ""
    return psp_provider, trader_username, provider_external_id


def _forward_appeal_to_provider(
    *,
    appeal: PayInAppeal,
    pay_in,
    file_bytes: bytes,
    filename: str,
    psp_provider: str,
    provider_external_id: str,
    trader_username: str,
) -> AppealProcessResult:
    provider_chat = _provider_chat(psp_provider=psp_provider, trader_username=trader_username)
    if provider_chat is None:
        appeal.status = PayInAppealStatus.NO_PROVIDER_CHAT
        appeal.error_message = (
            f"Нет Telegram-чата провайдера для PSP={psp_provider or '—'}, "
            f"trader={trader_username or '—'}"
        )
        appeal.save(update_fields=["status", "error_message"])
        _alert_appeal_not_forwarded(
            reason="no_provider_chat",
            pay_in_id=str(pay_in.id),
            appeal_id=str(appeal.id),
            chat_id=appeal.source_telegram_chat_id,
            message_id=appeal.source_telegram_message_id,
            extra=appeal.error_message,
        )
        return _partial("")

    from appeals.provider_actions import provider_keyboard
    from appeals.telegram_out import send_receipt_to_provider_chat, send_text_to_provider_chat

    raw_caption = _provider_caption(
        pay_in=pay_in,
        psp_provider=psp_provider,
        provider_external_id=provider_external_id,
    )
    caption = provider_safe_caption(
        raw_caption,
        fallback=str(pay_in.id),
        pay_in=pay_in,
    )
    ticket_file = bool(file_bytes) and is_merchant_ticket_file(filename=filename, file_bytes=file_bytes)
    has_media = bool(file_bytes) and not ticket_file
    keyboard = provider_keyboard(appeal.id)
    if not has_media:
        sent = send_text_to_provider_chat(
            chat_id=provider_chat.telegram_chat_id,
            text=caption,
            reply_markup=keyboard,
        )
    else:
        sent = send_receipt_to_provider_chat(
            chat_id=provider_chat.telegram_chat_id,
            file_bytes=file_bytes,
            filename=provider_safe_filename(filename, file_bytes),
            caption=caption,
            reply_markup=keyboard,
        )
    if not sent.ok:
        appeal.status = PayInAppealStatus.FAILED
        appeal.error_message = sent.error or "Не удалось отправить в чат провайдера"
        appeal.save(update_fields=["status", "error_message"])
        _alert_appeal_not_forwarded(
            reason="send_failed",
            pay_in_id=str(pay_in.id),
            appeal_id=str(appeal.id),
            chat_id=appeal.source_telegram_chat_id,
            message_id=appeal.source_telegram_message_id,
            extra=appeal.error_message,
        )
        return _partial("")

    appeal.status = PayInAppealStatus.SENT_TO_PROVIDER
    appeal.provider_chat_id = provider_chat.telegram_chat_id
    appeal.provider_message_id = sent.message_id
    appeal.provider_original_text = caption
    appeal.provider_has_media = has_media
    appeal.save(
        update_fields=[
            "status",
            "provider_chat_id",
            "provider_message_id",
            "provider_original_text",
            "provider_has_media",
        ]
    )
    return _pending("")


@transaction.atomic
def process_payment_page_receipt(
    *,
    pay_in,
    file_bytes: bytes,
    filename: str,
) -> AppealProcessResult:
    if not file_bytes:
        return _reject("Прикрепите чек (фото или файл).")

    order = pay_in.order
    if order is None:
        return _reject("Заявка без ордера.", recognized=True)

    if order.status.name not in {"New", "Money sent by user"}:
        return _reject("Неверный статус заявки.", recognized=True)

    if PayInAppeal.objects.filter(
        pay_in=pay_in,
        status__in=[
            PayInAppealStatus.CREATED,
            PayInAppealStatus.SENT_TO_PROVIDER,
            PayInAppealStatus.AWAITING_REJECT_REASON,
        ],
    ).exists():
        return _pending("Чек уже отправлен.")

    try:
        receipt_url = _upload_receipt(file_bytes, str(pay_in.id), filename or "receipt")
    except Exception as exc:
        return _reject(f"Не удалось сохранить чек: {exc}", recognized=True)

    _save_order_pic(order, receipt_url)

    psp_provider, trader_username, provider_external_id = _psp_meta_for_pay_in(pay_in)
    appeal = PayInAppeal.objects.create(
        pay_in=pay_in,
        in_order=order,
        source=PayInAppealSource.PAYMENT_PAGE,
        receipt_url=receipt_url,
        status=PayInAppealStatus.CREATED,
        psp_provider=psp_provider or "",
        provider_external_id=provider_external_id,
    )
    return _forward_appeal_to_provider(
        appeal=appeal,
        pay_in=pay_in,
        file_bytes=file_bytes,
        filename=provider_safe_filename(filename, file_bytes),
        psp_provider=psp_provider,
        provider_external_id=provider_external_id,
        trader_username=trader_username,
    )


def _combined_ticket_text(
    text: str,
    *,
    file_bytes: bytes,
    filename: str,
    ticket_file_bytes: bytes | None,
) -> tuple[str, bool]:
    """Merge captions with PDF text for ID resolve. Returns (text, uploaded_file_is_ticket)."""
    parts = [text or ""]
    file_is_ticket = is_merchant_ticket_file(filename=filename, file_bytes=file_bytes)

    def _append_pdf_text(data: bytes | None) -> None:
        if not data or not data.startswith(b"%PDF"):
            return
        extracted = extract_pdf_text(data)
        if extracted:
            parts.append(extracted)

    # Always mine PDFs for IDs — bank receipts and Melbet tickets both may carry the order id.
    _append_pdf_text(ticket_file_bytes)
    _append_pdf_text(file_bytes)
    if filename:
        parts.append(filename)

    combined = "\n".join(part.strip() for part in parts if part and part.strip())
    return combined, file_is_ticket


def process_merchant_appeal_message(
    *,
    chat_id: int,
    message_id: int,
    text: str,
    file_bytes: bytes,
    filename: str,
    ticket_file_bytes: bytes | None = None,
) -> AppealProcessResult:
    """Register a merchant-chat appeal and forward it to the provider.

    Not wrapped in one outer ``atomic``: freeze/arbitrage DB errors must not
    roll back PayInAppeal creation (Melbet 👎 / «внутренняя ошибка»).
    """
    chat = get_chat_counterparty(chat_id)
    if chat is None:
        return _skip()
    counterparty = chat.counterparty
    if counterparty.role != AppealCounterpartyRole.MERCHANT:
        return _skip()

    if not file_bytes:
        file_bytes = b""
        filename = filename or ""

    combined_text, file_is_ticket = _combined_ticket_text(
        text,
        file_bytes=file_bytes,
        filename=filename,
        ticket_file_bytes=ticket_file_bytes,
    )

    receipt_bytes = b"" if file_is_ticket else file_bytes
    receipt_name = "" if file_is_ticket else filename
    url_receipt_failed = False
    if not receipt_bytes:
        url_bytes, url_name = download_receipt_from_text(combined_text)
        if url_bytes:
            receipt_bytes = url_bytes
            receipt_name = url_name or "receipt.bin"
        elif find_receipt_urls(combined_text):
            url_receipt_failed = True
    has_receipt = bool(receipt_bytes)

    resolved = resolve_pay_in_from_message(combined_text)
    if not has_receipt:
        if resolved.error_code == "ambiguous_id" or is_followup_chatter(combined_text):
            return _skip()
        # Melbet often attaches the ticket itself as a PDF (hash filename or
        # "ticket.pdf"). The order is known, but that file must not be sent to
        # the provider. Open the appeal and send only the provider id.
        ticket_only = bool(ticket_file_bytes) or file_is_ticket
        # Aggrepay posts the receipt as a URL. If download failed but the order
        # is known, still forward text-only so the provider sees the dispute.
        url_only_forward = (
            url_receipt_failed and resolved.ok and resolved.pay_in is not None
        )
        if not (
            resolved.ok
            and resolved.pay_in is not None
            and (ticket_only or url_only_forward)
        ):
            if resolved.ok or resolved.recognized:
                # Expected Melbet wait for a real receipt attachment — not a forward bug.
                return _await_receipt(NEED_RECEIPT, recognized=True)
            if file_bytes:
                return _reject(ID_NOT_RECOGNIZED, recognized=True)
            return _skip()
        if url_only_forward:
            _alert_appeal_not_forwarded(
                reason="receipt_url_download_failed",
                pay_in_id=str(resolved.pay_in.id),
                chat_id=chat_id,
                message_id=message_id,
                extra="URL чека в тикете не скачался — шлём провайдеру без медиа",
            )

    if not resolved.ok or resolved.pay_in is None:
        # Pandapay often posts the receipt first, then edits the caption to add the ID.
        if resolved.error_code == "ambiguous_id" and resolved.error_message:
            return _reject(resolved.error_message, recognized=True)
        return _await_id(AWAIT_ID_EDIT, recognized=True)

    pay_in = resolved.pay_in
    if counterparty.merchant_id and pay_in.merchant_id != counterparty.merchant_id:
        logger.info(
            "appeal merchant mismatch chat_merchant=%s pay_in_merchant=%s pay_in=%s — accepting shared ops chat",
            counterparty.merchant_id,
            pay_in.merchant_id,
            pay_in.id,
        )

    existing = PayInAppeal.objects.filter(pay_in=pay_in).exclude(
        status__in=[
            PayInAppealStatus.FAILED,
            PayInAppealStatus.NO_PROVIDER_CHAT,
            PayInAppealStatus.DUPLICATE,
        ]
    )
    if existing.exists():
        return _duplicate(APPEAL_ALREADY_EXISTS)

    receipt_url = ""
    if receipt_bytes:
        try:
            receipt_url = _upload_receipt(receipt_bytes, str(pay_in.id), receipt_name or "receipt")
        except Exception:
            logger.exception("receipt upload failed")
            _alert_appeal_not_forwarded(
                reason="receipt_upload_failed",
                pay_in_id=str(pay_in.id),
                chat_id=chat_id,
                message_id=message_id,
                extra="Не удалось сохранить чек — апелляция не создана",
            )
            return _reject("Апелляция не принята: не удалось сохранить чек.", recognized=True)

    order = pay_in.order
    if receipt_url:
        try:
            _save_order_pic(order, receipt_url)
        except Exception:
            logger.exception("appeal order.pic save failed pay_in=%s", pay_in.id)

    try:
        psp_provider, trader_username, provider_external_id = _psp_meta_for_pay_in(pay_in)
    except Exception:
        logger.exception("appeal psp meta failed pay_in=%s", pay_in.id)
        psp_provider, trader_username, provider_external_id = "", "", ""

    with transaction.atomic():
        appeal = PayInAppeal.objects.create(
            pay_in=pay_in,
            in_order=order,
            source_counterparty=counterparty,
            source=PayInAppealSource.TELEGRAM_MERCHANT,
            receipt_url=receipt_url,
            status=PayInAppealStatus.CREATED,
            psp_provider=psp_provider or "",
            provider_external_id=provider_external_id,
            source_telegram_chat_id=chat_id,
            source_telegram_message_id=message_id,
        )

    # Best-effort: never block forwarding if freeze/insurance fails.
    try:
        _try_order_arbitrage(order)
    except Exception:
        logger.exception("appeal arbitrage after-create failed pay_in=%s", pay_in.id)

    return _forward_appeal_to_provider(
        appeal=appeal,
        pay_in=pay_in,
        file_bytes=receipt_bytes,
        filename=provider_safe_filename(receipt_name, receipt_bytes) if receipt_bytes else "",
        psp_provider=psp_provider,
        provider_external_id=provider_external_id,
        trader_username=trader_username,
    )
