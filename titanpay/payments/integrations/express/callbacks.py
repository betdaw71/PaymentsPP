"""Signed status webhooks from us to Express."""
from __future__ import annotations

import logging

import requests

from payments.integrations.express.models import ExpressOrder
from payments.integrations.express.services import dec_str
from payments.integrations.express.signing import sign_webhook

logger = logging.getLogger(__name__)

_STATUS_MAP = {
    "Success": "success",
    "Failed": "failed",
    "Declined": "failed",
    "In Progress": "payment_wait",
    "New": "payment_wait",
    "Money sent by user": "payed",
    "Arbitrage": "payed",
    "Canceled": "canceled",
    "Cancelled": "canceled",
}


def map_payin_status(name: str | None) -> str:
    return _STATUS_MAP.get(name or "", "payment_wait")


def webhook_payload(order: ExpressOrder, event: str = "status_changed") -> dict:
    body = {"id": order.external_id, "event": event, "status": order.status}
    if order.status == "success":
        body["paid_amount"] = dec_str(order.paid_amount)
        body["net_usdt"] = dec_str(order.net_usdt)
    return body


def send_order_webhook(order: ExpressOrder, event: str = "status_changed") -> None:
    secret = order.config.webhook_secret
    url = order.webhook_url
    if not secret or not url:
        return
    body, digest = sign_webhook(webhook_payload(order, event), url, secret)
    try:
        response = requests.post(
            url,
            data=body.encode(),
            headers={"Content-Type": "application/json", "SIGN": digest},
            timeout=30,
        )
        logger.info("express webhook %s %s", response.status_code, (response.text or "")[:200])
    except requests.RequestException as exc:
        logger.warning("express webhook failed: %s", exc)


def try_send_express_payin_callback(pay_in, status_name: str | None = None) -> bool:
    try:
        order = pay_in.express_order
    except Exception:
        # A missing Express row, or the table before migrate, must leave every other merchant callback alone.
        return False
    mapped = map_payin_status(status_name or (pay_in.status.name if pay_in.status_id else ""))
    fields = ["status", "updated_at"]
    order.status = mapped
    if mapped == "success" and order.paid_amount is None:
        from payments.integrations.express.services import net_usdt_for

        order.paid_amount = pay_in.amount
        order.net_usdt = net_usdt_for(order.method, pay_in.amount)
        fields.extend(["paid_amount", "net_usdt"])
    order.save(update_fields=fields)
    send_order_webhook(order)
    return True
