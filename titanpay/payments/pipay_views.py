"""Inbound callbacks (POST /api/v1/webhooks/psp/pipay/). Signature is HMAC-SHA256 of the raw body."""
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
from payments.pipay_client import pipay_signature_ok, pipay_webhook_outcome, resolve_pipay_webhook_session
from payments.psp_payin import handle_psp_success_webhook
from trade.models import InOrder

logger = logging.getLogger(__name__)


def _order_ids(body: dict) -> tuple[str, str]:
    result = body.get("result") if isinstance(body.get("result"), dict) else {}
    order_id = str(body.get("orderId") or result.get("orderId") or "")
    provider_id = str(body.get("id") or result.get("id") or "")
    return order_id, provider_id


class PipayWebhookView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        raw = request.body or b""
        signature = request.META.get("HTTP_SIGNATURE") or ""
        if not pipay_signature_ok(raw, signature):
            logger.warning("pipay webhook: bad signature")
            return Response({"ok": False, "error": "bad_signature"}, status=status.HTTP_403_FORBIDDEN)
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            return Response({"ok": False, "error": "bad_json"}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(body, dict):
            return Response({"ok": False, "error": "bad_json"}, status=status.HTTP_400_BAD_REQUEST)

        order_id, provider_id = _order_ids(body)
        session = resolve_pipay_webhook_session(order_id or None, provider_id or None)
        if session is None:
            logger.warning("pipay webhook: unknown order %s", order_id)
            return Response({"ok": False, "error": "unknown_order"}, status=status.HTTP_404_NOT_FOUND)

        outcome = pipay_webhook_outcome(body)
        result = body.get("result") if isinstance(body.get("result"), dict) else body
        session.last_webhook_payload = body
        session.last_notified_state = str((result or {}).get("state") or "")[:64]
        if provider_id and not session.provider_payment_id:
            session.provider_payment_id = provider_id[:128]
        session.save()

        if outcome == "success":
            return self._success(session, body)
        if outcome == "fail":
            return self._fail(session)
        return Response({"ok": True, "ignored": True})

    def _success(self, session, body: dict) -> Response:
        pay_in = session.pay_in
        if not pay_in or not pay_in.order_id:
            return Response({"ok": False, "error": "no_pay_in"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            with transaction.atomic():
                locked = InOrder.objects.select_for_update().get(pk=pay_in.order_id)
                handle_psp_success_webhook(locked, body)
        except ValidationError:
            logger.warning("pipay success webhook bad state PayIn=%s", pay_in.id)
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
                    logger.exception("pipay webhook deal_time_expired")
            if not closed and locked_pi.status and locked_pi.status.name not in ("Success", "Failed", "Declined"):
                locked_pi.failed()
        return Response({"ok": True})
