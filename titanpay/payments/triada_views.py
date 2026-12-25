"""Inbound callbacks (POST /api/v1/webhooks/psp/triada/). Auth is X-Notification-Token."""
from __future__ import annotations

import json
import logging

from django.db import transaction
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from payments.models import PayIn
from payments.psp_payin import handle_psp_success_webhook
from payments.triada_client import (
    resolve_triada_webhook_session,
    triada_notification_token_ok,
    triada_webhook_invoice,
    triada_webhook_outcome,
)
from trade.models import InOrder

logger = logging.getLogger(__name__)


class TriadaWebhookView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        raw = request.body or b""
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            return Response({"ok": False, "error": "bad_json"}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(body, dict):
            return Response({"ok": False, "error": "bad_json"}, status=status.HTTP_400_BAD_REQUEST)

        invoice = triada_webhook_invoice(body)
        invoice_id = str(invoice.get("id") or "")
        internal_id = str(invoice.get("internalId") or "")
        session = resolve_triada_webhook_session(invoice_id or None, internal_id or None)
        if session is None:
            logger.warning("triada webhook: unknown invoice %s", invoice_id)
            return Response({"ok": False, "error": "unknown_order"}, status=status.HTTP_404_NOT_FOUND)

        token = request.META.get("HTTP_X_NOTIFICATION_TOKEN") or ""
        if not triada_notification_token_ok(token, session.notification_token):
            logger.warning("triada webhook: bad notification token")
            return Response({"ok": False, "error": "bad_token"}, status=status.HTTP_403_FORBIDDEN)

        outcome = triada_webhook_outcome(body)
        state = str(invoice.get("status") or "")
        session.last_webhook_payload = body
        session.last_notified_state = state[:64]
        if invoice_id and not session.provider_invoice_id:
            session.provider_invoice_id = invoice_id[:128]
        session.save()

        if outcome == "success":
            return self._success(session, invoice)
        if outcome == "fail":
            return self._fail(session)
        return Response({"ok": True, "ignored": True})

    def _success(self, session, invoice: dict) -> Response:
        pay_in = session.pay_in
        if not pay_in or not pay_in.order_id:
            return Response({"ok": False, "error": "no_pay_in"}, status=status.HTTP_400_BAD_REQUEST)
        paid = invoice.get("receivedSumFromTaker")
        webhook_body = dict(invoice)
        if isinstance(paid, dict) and paid.get("amount") is not None:
            webhook_body["amount"] = paid.get("amount")
        try:
            with transaction.atomic():
                locked = InOrder.objects.select_for_update().get(pk=pay_in.order_id)
                handle_psp_success_webhook(locked, webhook_body)
        except ValidationError:
            logger.warning("triada success webhook bad state PayIn=%s", pay_in.id)
            return Response({"ok": False, "error": "bad_inorder_state"}, status=status.HTTP_409_CONFLICT)
        return Response({"ok": True})

    def _fail(self, session) -> Response:
        pay_in = session.pay_in
        if not pay_in or not pay_in.order_id:
            return Response({"ok": True})
        with transaction.atomic():
            locked = InOrder.objects.select_for_update().get(pk=pay_in.order_id)
            if locked.status and locked.status.name == "Completed":
                return Response({"ok": True, "idempotent": True})
            locked_pi = PayIn.objects.select_for_update().get(pk=pay_in.pk)
            closed = False
            if locked.status and locked.status.name in ("New", "Money sent by user"):
                try:
                    locked.deal_time_expired()
                    closed = True
                except Exception:
                    logger.exception("triada webhook deal_time_expired")
            if not closed and locked_pi.status and locked_pi.status.name not in ("Success", "Failed", "Declined"):
                locked_pi.failed()
        return Response({"ok": True})
