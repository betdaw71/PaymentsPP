from __future__ import annotations

import logging
from decimal import Decimal
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests
from django.db import transaction

from payments.integrations.bitwire.models import BitwireOrderSession
from payments.integrations.bitwire.signing import sign_value

logger = logging.getLogger(__name__)


def _session_for_payin(pay_in) -> BitwireOrderSession | None:
    try:
        return pay_in.bitwire_session
    except BitwireOrderSession.DoesNotExist:
        return None
    except AttributeError:
        return None


def _session_for_payout(pay_out) -> BitwireOrderSession | None:
    try:
        return pay_out.bitwire_session
    except BitwireOrderSession.DoesNotExist:
        return None
    except AttributeError:
        return None


def bitwire_status_for_payin(pay_in, status_name: str | None) -> str | None:
    order = getattr(pay_in, "order", None)
    order_status = getattr(getattr(order, "status", None), "name", "") or ""
    if order_status == "Arbitrage" or status_name == "Arbitrage":
        return "DISPUTE"
    if status_name == "Success" or order_status == "Completed":
        return "COMPLETED"
    if order_status == "Expired":
        return "EXPIRED"
    if status_name in {"Failed", "Declined", "Cancelled"} or order_status in {
        "Cancelled",
        "Cancelled by trader",
        "Cancelled by support",
        "Cannot process",
    }:
        return "CANCELED"
    return None


def bitwire_status_for_payout(pay_out, status_name: str | None) -> str | None:
    order = getattr(pay_out, "order", None)
    order_status = getattr(getattr(order, "status", None), "name", "") or ""
    if order_status == "Arbitrage":
        return "DISPUTE"
    if status_name == "Success" or order_status == "Completed":
        return "COMPLETED"
    if order_status == "Expired" or status_name == "Expired":
        return "EXPIRED"
    if status_name in {"Failed", "Declined"} or order_status in {
        "Cancelled by support",
        "Cannot process",
    }:
        return "CANCELED"
    return None


def _callback_url(base: str, params: dict) -> str:
    parsed = urlparse(base)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query.update({key: value for key, value in params.items() if value not in (None, "")})
    return urlunparse(parsed._replace(query=urlencode(query)))


def _deliver(session_id, status: str, amount, rate) -> None:
    session = BitwireOrderSession.objects.select_related("config").filter(id=session_id).first()
    if session is None or session.cancelled_by_provider:
        return
    if session.last_notified_status == "COMPLETED":
        return
    if session.last_notified_status == status and status != "DISPUTE":
        return
    params = {"id": session.internal_id, "status": status}
    if status == "COMPLETED" and amount is not None:
        params["reconciliationAmount"] = f"{Decimal(amount).quantize(Decimal('0.01'))}"
    if status == "COMPLETED" and rate is not None and Decimal(rate) > 0:
        params["reconciliationRate"] = f"{Decimal(rate).quantize(Decimal('0.0001'))}"
    url = _callback_url(session.callback_url, params)
    headers = {"X-Signature": sign_value(session.config.secret_key, session.internal_id), "Accept": "application/json"}
    try:
        response = requests.get(url, headers=headers, timeout=15)
        code = response.status_code
    except requests.RequestException:
        logger.exception("BitWire callback failed order=%s", session.internal_id)
        return
    if 200 <= code < 300:
        session.last_notified_status = status
        session.save(update_fields=["last_notified_status"])
    else:
        logger.warning("BitWire callback HTTP %s order=%s status=%s", code, session.internal_id, status)


def _schedule(session: BitwireOrderSession, status: str, amount, rate) -> None:
    session_id = session.id

    def _send() -> None:
        _deliver(session_id, status, amount, rate)

    transaction.on_commit(_send)


def try_send_bitwire_payin_callback(pay_in, *, status_name: str | None) -> bool:
    session = _session_for_payin(pay_in)
    if session is None:
        return False
    if session.cancelled_by_provider:
        return True
    mapped = bitwire_status_for_payin(pay_in, status_name)
    if mapped is None:
        return True
    amount = pay_in.amount
    usd = getattr(getattr(pay_in, "order", None), "usd_amount", None)
    rate = None
    if usd and Decimal(usd) > 0:
        rate = Decimal(pay_in.amount) / Decimal(usd)
    _schedule(session, mapped, amount, rate)
    return True


def try_send_bitwire_payout_callback(pay_out, *, status_name: str | None) -> bool:
    session = _session_for_payout(pay_out)
    if session is None:
        return False
    if session.cancelled_by_provider:
        return True
    mapped = bitwire_status_for_payout(pay_out, status_name)
    if mapped is None:
        return True
    amount = pay_out.amount
    usd = getattr(getattr(pay_out, "order", None), "usd_amount", None)
    rate = None
    if usd and Decimal(usd) > 0:
        rate = Decimal(pay_out.amount) / Decimal(usd)
    _schedule(session, mapped, amount, rate)
    return True
