"""Inbound commands on the admin-alert Telegram bot: balances and expenses."""
from __future__ import annotations

import logging
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import requests
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction

from payments.admin_alerts import _bot_token, _chat_id

logger = logging.getLogger(__name__)
OFFSET_KEY = "admin_bot:update_offset"
PENDING_REPLY_TTL = 60 * 60 * 24 * 7

HELP = (
    "Касса / балансы:\n"
    "/lookup <ID заявки>\n"
    "Перерасчёт заявки приходит сюда кнопками Подтвердить / Отклонить.\n"
    "касса\n"
    "обнови баланс провайдера payplat1 на 1234.56\n"
    "обнови баланс мерча mostbet на 2800\n"
    "пополни провайдера payplat1 100 комментарий\n"
    "пополни мерча mostbet 100 комментарий\n"
    "списать провайдера payplat1 50 комментарий\n"
    "списать мерча mostbet 50 комментарий\n"
    "расход 40 хостинг\n"
    "\n"
    "Melbet prepaid (KZT debit):\n"
    "melbet 456.14+4.5%=476.666\n"
    "476.6*2000=953200\n"
    "\n"
    "Вывод мерча (последний address):\n"
    "заявка aggrepay на вывод на 4000\n"
    "/help"
)

# rate*usdt[=kzt] — Melbet prepaid lines like «476.6*2000=953 200»
# Numbers allow spaces/nbsp as thousands separators, but NOT newlines (\s would span lines).
_NUM = r"[0-9](?:[0-9\u00a0 .,]*[0-9]|[0-9]*)"
_MELBET_MUL_RE = re.compile(
    rf"(?P<a>{_NUM})\s*[*×x]\s*(?P<b>{_NUM})"
    rf"(?:\s*=\s*(?P<c>{_NUM}))?",
    re.IGNORECASE,
)
_WITHDRAW_RE = re.compile(
    rf"^(?:заявка\s+)?(?P<user>\w+)\s+на\s+вывод\s+(?:на\s+)?(?P<amount>{_NUM})\s*$"
    rf"|^(?:заявка\s+на\s+вывод|вывод)\s+(?P<user2>\w+)\s+(?:на\s+)?(?P<amount2>{_NUM})\s*$",
    re.IGNORECASE,
)


def _amount(raw: str) -> Decimal:
    return _loose_decimal(raw).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _loose_decimal(raw: str) -> Decimal:
    """Parse numbers with spaces as thousands and comma/dot decimals."""
    s = re.sub(r"\s+", "", str(raw or "").strip().replace("\u00a0", ""))
    if not s:
        raise InvalidOperation("empty number")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    return Decimal(s)


def _pick_rate_usdt(a: Decimal, b: Decimal) -> tuple[Decimal, Decimal]:
    """Prefer KZT/USDT rate (~100–2000) as rate and the other side as USDT."""
    if Decimal("50") <= a <= Decimal("2000") and b >= Decimal("10"):
        return a, b
    if Decimal("50") <= b <= Decimal("2000") and a >= Decimal("10"):
        return b, a
    return a, b


def parse_melbet_prepaid(text: str) -> dict | None:
    """Parse Melbet crypto prepaid messages into rate + USDT.

    Example::

        melbet 456.14+4.5%=476,666
        476.6*2000=953 200
    """
    raw = (text or "").strip()
    if not raw:
        return None
    m_user = re.search(r"\b(melbet(?:_test)?)\b", raw, re.IGNORECASE)
    if not m_user:
        return None
    username = m_user.group(1).lower()
    mul = _MELBET_MUL_RE.search(raw)
    if not mul:
        return None
    a = _loose_decimal(mul.group("a"))
    b = _loose_decimal(mul.group("b"))
    rate, usdt = _pick_rate_usdt(a, b)
    if rate <= 0 or usdt <= 0:
        return None
    kzt = (rate * usdt).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if mul.group("c"):
        stated = _loose_decimal(mul.group("c")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        # Allow 1 KZT rounding drift vs typed total.
        if abs(stated - kzt) > Decimal("1.00"):
            raise ValueError(
                f"не сходится: {rate}*{usdt}={kzt}, в сообщении указано {stated}"
            )
        kzt = stated
    if usdt == usdt.to_integral_value():
        usdt = usdt.to_integral_value()
    else:
        usdt = usdt.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {
        "op": "melbet_prepaid",
        "username": username,
        "rate": rate,
        "usdt": usdt,
        "kzt": kzt,
    }


def parse_merchant_withdraw(text: str) -> dict | None:
    """Parse «заявка aggrepay на вывод на 4000»."""
    raw = (text or "").strip()
    if not raw:
        return None
    m = _WITHDRAW_RE.match(raw)
    if not m:
        return None
    username = (m.group("user") or m.group("user2") or "").strip()
    amount_raw = (m.group("amount") or m.group("amount2") or "").strip()
    if not username or not amount_raw:
        return None
    if username.lower() in {"на", "мерча", "мерчанта", "провайдера"}:
        return None
    return {
        "op": "merchant_withdraw",
        "username": username,
        "amount": _amount(amount_raw),
    }


def parse_command(text: str) -> dict | None:
    if not text:
        return None
    raw = text.strip()
    low = raw.lower()
    if low in ("/help", "help", "помощь"):
        return {"op": "help"}
    lookup = re.match(r"^/lookup(?:@\w+)?(?:\s+([\s\S]+))?$", raw, re.I)
    if lookup:
        query = (lookup.group(1) or "").strip()
        if not query:
            return {"op": "lookup_help"}
        return {"op": "lookup", "query": query}
    if low in ("касса", "/касса", "cash"):
        return {"op": "cash"}
    m = re.match(
        r"^(?:обнови\s+баланс|обновить\s+баланс)\s+(провайдера|мерча|мерчанта)\s+(\S+)\s+на\s+([-\d.,]+)\s*$",
        raw,
        re.I,
    )
    if m:
        kind = "trader" if m.group(1).lower().startswith("провайд") else "merchant"
        return {"op": "set", "kind": kind, "username": m.group(2), "amount": _amount(m.group(3))}
    m = re.match(
        r"^(пополни|списать)\s+(провайдера|мерча|мерчанта)\s+(\S+)\s+([-\d.,]+)(?:\s+(.+))?$",
        raw,
        re.I,
    )
    if m:
        sign = 1 if m.group(1).lower().startswith("пополн") else -1
        kind = "trader" if m.group(2).lower().startswith("провайд") else "merchant"
        comment = (m.group(5) or "").strip() or "admin telegram"
        return {
            "op": "delta",
            "kind": kind,
            "username": m.group(3),
            "amount": _amount(m.group(4)) * sign,
            "comment": comment,
        }
    m = re.match(r"^расход\s+([-\d.,]+)\s+(.+)$", raw, re.I)
    if m:
        return {"op": "expense", "amount": _amount(m.group(1)), "comment": m.group(2).strip()}
    prepaid = parse_melbet_prepaid(raw)
    if prepaid is not None:
        return prepaid
    withdraw = parse_merchant_withdraw(raw)
    if withdraw is not None:
        return withdraw
    return None


def _merchant_usdt(username: str):
    from merchant.models import Merchant

    m = Merchant.objects.select_related("user", "balance").filter(user__username__iexact=username).first()
    if m is None or m.balance_id is None:
        raise ValueError(f"мерч {username} не найден или без USDT баланса")
    return m, m.balance


def _trader_usdt(username: str):
    from basics.models import Trader

    t = Trader.objects.select_related("user", "balance_usdt").filter(user__username__iexact=username).first()
    if t is None or t.balance_usdt_id is None:
        raise ValueError(f"провайдер/трейдер {username} не найден")
    return t, t.balance_usdt


def _move(balance, delta: Decimal, comment: str, *, allow_negative: bool = False):
    from basics.models import Balance
    from trade.models import Transaction, TransactionType

    if delta == 0:
        return
    chain = Balance.objects.get(type=3)
    if delta > 0:
        Transaction.create(
            _from=chain,
            _to=balance,
            value=delta,
            _transaction_type=TransactionType.objects.get(name="Deposit"),
            _comment=comment,
        )
    else:
        # Admin merchant debit may take the USDT balance below zero.
        Transaction.create(
            _from=balance,
            _to=chain,
            value=-delta,
            _transaction_type=TransactionType.objects.get(name="Charge"),
            _comment=comment,
            allow_negative=allow_negative,
        )


def _format_lookup(query: str) -> str:
    from appeals.id_resolve import resolve_pay_in_from_message
    from appeals.views import _collect_deal_ids

    resolved = resolve_pay_in_from_message(query)
    if not resolved.ok or resolved.pay_in is None:
        return resolved.error_message or "Заявка не найдена."
    data = _collect_deal_ids(resolved.pay_in)
    lines = ["Все ID по сделке"]
    labels = (
        ("pay_in_id", "PayIn"),
        ("in_order_id", "InOrder"),
        ("merchant_order_id", "Merchant order"),
        ("status", "PayIn status"),
        ("in_order_status", "InOrder status"),
        ("amount", "Amount"),
        ("merchant", "Merchant"),
        ("trader", "Trader"),
    )
    for key, label in labels:
        val = data.get(key)
        if val:
            lines.append(f"{label}: {val}")
    for key, val in data.items():
        if key.endswith("_external_id") and val:
            lines.append(f"{key}: {val}")
        elif key.endswith("_provider_id") and val:
            lines.append(f"{key}: {val}")
    return "\n".join(lines)


def _validation_message(exc: ValidationError) -> str:
    if hasattr(exc, "message_dict") and exc.message_dict:
        parts = []
        for key, vals in exc.message_dict.items():
            if isinstance(vals, (list, tuple)):
                parts.append(f"{key}: {', '.join(str(v) for v in vals)}")
            else:
                parts.append(f"{key}: {vals}")
        return "; ".join(parts) or str(exc)
    if getattr(exc, "messages", None):
        return "; ".join(str(m) for m in exc.messages)
    return str(exc)


def _handle_melbet_prepaid(cmd: dict) -> str:
    from merchant.kzt_settlement import debit_melbet_crypto_prepaid, ensure_kzt_balances, get_melbet_merchant
    from trade.models import Transaction

    username = cmd["username"]
    rate = Decimal(str(cmd["rate"]))
    usdt = Decimal(str(cmd["usdt"]))
    kzt = Decimal(str(cmd["kzt"]))
    merchant = get_melbet_merchant(username)
    if merchant is None:
        raise ValueError(f"мерч {username} не найден")
    merchant = ensure_kzt_balances(merchant)
    merchant.refresh_from_db()
    bal = merchant.balance_kzt
    comment = f"Manual crypto prepaid {usdt} USDT @ {rate} = {kzt} KZT"
    dup = Transaction.objects.filter(from_balance=bal, comment=comment, value=kzt).first()
    if dup is not None:
        return f"уже проведено: tx={dup.id} {comment} (balance_kzt={bal.amount})"
    before = Decimal(str(bal.amount))
    with transaction.atomic():
        tx = debit_melbet_crypto_prepaid(
            merchant,
            usdt_amount=usdt,
            rate=rate,
            comment=comment,
        )
        bal.refresh_from_db()
    return (
        f"melbet prepaid: -{kzt} KZT ({usdt} USDT @ {rate})\n"
        f"tx={tx.id}\n"
        f"balance_kzt: {before} → {bal.amount}"
    )


def _handle_merchant_withdraw(cmd: dict) -> str:
    from merchant.models import Merchant
    from trade.models import WithdrawalRequest

    username = cmd["username"]
    amount = Decimal(str(cmd["amount"]))
    if amount <= 0:
        raise ValueError("сумма вывода должна быть > 0")
    merchant = (
        Merchant.objects.select_related("user", "balance")
        .filter(user__username__iexact=username)
        .first()
    )
    if merchant is None:
        raise ValueError(f"мерч {username} не найден")
    if merchant.balance_id is None:
        raise ValueError(f"у мерча {username} нет USDT баланса")
    user = merchant.user
    last = (
        WithdrawalRequest.objects.filter(from_user=user)
        .exclude(address_to="")
        .order_by("-date")
        .first()
    )
    if last is None:
        raise ValueError(f"нет прошлого адреса вывода у {username} — создайте вывод вручную один раз")
    before = Decimal(str(merchant.balance.amount))
    with transaction.atomic():
        wr = WithdrawalRequest.create(
            amount=amount,
            _from=merchant.balance,
            address_to=last.address_to,
            from_user=user,
        )
        merchant.balance.refresh_from_db()
    return (
        f"заявка на вывод {user.username}: {amount} USDT\n"
        f"id={wr.id} status={wr.status}\n"
        f"address={wr.address_to}\n"
        f"balance: {before} → {merchant.balance.amount}"
    )


def handle_command(cmd: dict) -> str:
    if cmd["op"] == "help":
        return HELP
    if cmd["op"] == "lookup_help":
        return "Использование: /lookup <ID заявки>"
    if cmd["op"] == "lookup":
        return _format_lookup(cmd["query"])
    if cmd["op"] == "cash":
        from basics.cash_register import format_telegram

        return format_telegram()
    if cmd["op"] == "expense":
        from basics.models import PlatformExpense

        if cmd["amount"] <= 0:
            return "сумма расхода должна быть > 0"
        PlatformExpense.objects.create(amount=cmd["amount"], comment=cmd["comment"][:256], source="telegram")
        return f"расход {cmd['amount']} USDT записан: {cmd['comment'][:80]}"
    if cmd["op"] == "melbet_prepaid":
        return _handle_melbet_prepaid(cmd)
    if cmd["op"] == "merchant_withdraw":
        return _handle_merchant_withdraw(cmd)
    if cmd["kind"] == "merchant":
        obj, bal = _merchant_usdt(cmd["username"])
        label = f"мерч {obj.user.username}"
    else:
        obj, bal = _trader_usdt(cmd["username"])
        label = f"провайдер {obj.user.username}"
    before = Decimal(str(bal.amount))
    allow_negative = cmd["kind"] == "merchant"
    with transaction.atomic():
        if cmd["op"] == "set":
            delta = cmd["amount"] - before
            _move(bal, delta, f"admin set {label} to {cmd['amount']}", allow_negative=allow_negative)
        else:
            _move(bal, cmd["amount"], f"admin {cmd['comment']}"[:256], allow_negative=allow_negative)
        bal.refresh_from_db()
    return f"{label}: {before} → {bal.amount} USDT"


def _handle_recalc_callback(callback: dict, allowed_chat: str) -> bool:
    from payments.recalc_confirm import (
        answer_callback,
        apply_recalc_decision,
        edit_admin_message,
        parse_recalc_callback,
    )

    callback_id = str(callback.get("id") or "")
    message = callback.get("message") or {}
    chat_id = str((message.get("chat") or {}).get("id") or "")
    parsed = parse_recalc_callback(callback.get("data") or "")
    if parsed is None:
        return False
    if chat_id != str(allowed_chat):
        answer_callback(callback_id, "Нет доступа")
        return False
    side, order_id, approve = parsed
    try:
        result = apply_recalc_decision(side, order_id, approve)
    except Exception:
        logger.exception("recalc confirm failed order=%s", order_id)
        result = "Ошибка выполнения"
    answer_callback(callback_id, result)
    original = message.get("text") or ""
    edit_admin_message(chat_id, message.get("message_id"), f"{original}\n\nИтог: {result}")
    return True


def _pending_reply_key(update_id: int) -> str:
    return f"admin_bot:pending_reply:{update_id}"


def _success_reply(reply: str) -> str:
    text = (reply or "").strip()
    if not text:
        return "Готово."
    if text.startswith("Готово.") or text.startswith("ошибка"):
        return text
    return f"Готово.\n{text}"


def send_admin_bot_reply(text: str, *, chat_id: str, reply_to_message_id=None) -> bool:
    """Ответ в тот же чат, откуда пришла команда."""
    token = _bot_token()
    chat = str(chat_id or "").strip()
    body = (text or "").strip()
    if not token or not chat or not body:
        return False
    payload = {"chat_id": chat, "text": body}
    if reply_to_message_id:
        payload["reply_to_message_id"] = reply_to_message_id
        payload["allow_sending_without_reply"] = True
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for attempt in range(3):
        try:
            response = requests.post(url, json=payload, timeout=15)
            data = response.json()
        except Exception as exc:
            logger.error("admin bot reply failed attempt=%s: %s", attempt + 1, exc)
            continue
        if data.get("ok"):
            return True
        logger.error("admin bot reply rejected: %s", data)
    return False


def _deliver_pending_reply(pending: dict) -> bool:
    return send_admin_bot_reply(
        pending.get("text") or "",
        chat_id=str(pending.get("chat_id") or ""),
        reply_to_message_id=pending.get("reply_to_message_id"),
    )


def poll_admin_bot() -> int:
    token = _bot_token()
    allowed = _chat_id()
    if not token or not allowed:
        return 0
    offset = cache.get(OFFSET_KEY) or 0
    try:
        response = requests.get(
            f"https://api.telegram.org/bot{token}/getUpdates",
            params={"timeout": 0, "offset": offset, "allowed_updates": ["message", "callback_query"]},
            timeout=20,
        )
        payload = response.json()
    except Exception as exc:
        logger.error("admin bot getUpdates failed: %s", exc)
        return 0
    if not payload.get("ok"):
        logger.error("admin bot getUpdates rejected: %s", payload)
        return 0
    handled = 0
    last_id = offset
    for upd in payload.get("result") or []:
        update_id = int(upd.get("update_id", 0))
        pending_key = _pending_reply_key(update_id)
        pending = cache.get(pending_key)
        if pending:
            # Команда уже выполнена: повторяем только ответ, без второго списания.
            if _deliver_pending_reply(pending):
                cache.delete(pending_key)
                last_id = max(last_id, update_id + 1)
                handled += 1
                continue
            logger.error("admin bot reply still pending update=%s", update_id)
            break
        callback = upd.get("callback_query")
        if callback:
            if _handle_recalc_callback(callback, allowed):
                handled += 1
            last_id = max(last_id, update_id + 1)
            continue
        msg = upd.get("message") or {}
        chat = str((msg.get("chat") or {}).get("id") or "")
        if chat != str(allowed):
            last_id = max(last_id, update_id + 1)
            continue
        text = msg.get("text") or ""
        try:
            cmd = parse_command(text)
            if cmd is None:
                last_id = max(last_id, update_id + 1)
                continue
            reply = _success_reply(handle_command(cmd))
        except (InvalidOperation, ValueError) as exc:
            reply = f"ошибка: {exc}"
        except ValidationError as exc:
            reply = f"ошибка: {_validation_message(exc)}"
        except Exception:
            logger.exception("admin bot command failed: %s", text)
            reply = "ошибка выполнения"
        pending = {
            "text": reply,
            "chat_id": chat,
            "reply_to_message_id": msg.get("message_id"),
        }
        cache.set(pending_key, pending, timeout=PENDING_REPLY_TTL)
        if _deliver_pending_reply(pending):
            cache.delete(pending_key)
            last_id = max(last_id, update_id + 1)
            handled += 1
            continue
        logger.error("admin bot reply failed after command update=%s", update_id)
        break
    if last_id != offset:
        cache.set(OFFSET_KEY, last_id, timeout=60 * 60 * 24 * 30)
    return handled
