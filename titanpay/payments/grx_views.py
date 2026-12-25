"""Inbound GRX callbacks (POST /api/v1/webhooks/psp/grx/).

The acquiring doc does not sign the body. Callers are limited to the published
callback IPs. Final success status is ``closed``; ``paid`` stays pending.
"""
from __future__ import annotations

import json
import logging

from django.db import transaction
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from payments.grx_client import grx_webhook_ip_allowed, grx_webhook_outcome, resolve_grx_webhook_session
from payments.models import GrxPayInSession, PayIn
from payments.payin_trace import Direction, trace_log
from payments.psp_payin import handle_psp_success_webhook
from trade.models import InOrder

logger = logging.getLogger(__name__)


def _client_ip(request) -> str:
    forwarded = (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    return forwarded or (request.META.get("REMOTE_ADDR") or "")


class GrxWebhookView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        if not grx_webhook_ip_allowed(_client_ip(request)):
            logger.warning("GRX webhook: ip rejected %s", _client_ip(request))
            return Response({"ok": False, "error": "forbidden_ip"}, status=status.HTTP_403_FORBIDDEN)

        raw = request.body or b""
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            body = request.data if isinstance(request.data, dict) else {}
        if not isinstance(body, dict):
            body = {}

        merchant_payment_id = body.get("merchant_payment_id") or body.get("merchantPaymentId")
        provider_id = body.get("id") or body.get("trade_id")
        session = resolve_grx_webhook_session(
            merchant_payment_id=str(merchant_payment_id) if merchant_payment_id else None,
            provider_id=str(provider_id) if provider_id else None,
        )
        if session is None:
            logger.warning("GRX webhook: session not found merchant_payment_id=%s id=%s", merchant_payment_id, provider_id)
            return Response({"ok": False, "error": "unknown_order"}, status=status.HTTP_404_NOT_FOUND)

        outcome = grx_webhook_outcome(body)
        trace_log(
            pay_in=session.pay_in,
            direction=Direction.GRX_WEBHOOK,
            body=body,
            http_method="POST",
            url="/api/v1/webhooks/psp/grx/",
            note=f"status={body.get('status')}",
        )
        session.last_webhook_payload = body
        session.last_notified_status = str(body.get("status") or "")[:64]
        if provider_id and not session.provider_trade_id:
            session.provider_trade_id = str(provider_id)
        session.save()

        if outcome == "success":
            return self._handle_success(session, body)
        if outcome == "fail":
            return self._handle_terminal_fail(session)
        return Response({"ok": True, "ignored": True})

    def _handle_success(self, session: GrxPayInSession, body: dict) -> Response:
        pay_in = session.pay_in
        if not pay_in or not pay_in.order_id:
            return Response({"ok": False, "error": "no_pay_in"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            with transaction.atomic():
                locked = InOrder.objects.select_for_update().get(pk=pay_in.order_id)
                handle_psp_success_webhook(locked, body)
        except ValidationError as exc:
            logger.warning("GRX success webhook bad state PayIn=%s detail=%s", pay_in.id, exc.detail)
            return Response({"ok": False, "error": "bad_inorder_state"}, status=status.HTTP_409_CONFLICT)
        return Response({"ok": True})

    def _handle_terminal_fail(self, session: GrxPayInSession) -> Response:
        pay_in = session.pay_in
        if not pay_in or not pay_in.order_id:
            return Response({"ok": True})
        with transaction.atomic():
            locked = InOrder.objects.select_for_update().get(pk=pay_in.order_id)
            if locked.status and locked.status.name == "Completed":
                return Response({"ok": True, "idempotent": True})
            locked_pi = PayIn.objects.select_for_update().get(pk=pay_in.pk)
            inorder_closed = False
            if locked.status and locked.status.name in ("New", "Money sent by user"):
                try:
                    locked.deal_time_expired()
                    inorder_closed = True
                except Exception:
                    logger.exception("GRX webhook deal_time_expired")
            if (
                not inorder_closed
                and locked_pi.status
                and locked_pi.status.name not in ("Success", "Failed", "Declined")
            ):
                locked_pi.failed()
        return Response({"ok": True})
