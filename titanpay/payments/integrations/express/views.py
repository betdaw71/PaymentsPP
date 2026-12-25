"""HTTP API Express calls on api.avapay.net."""
from __future__ import annotations

import hmac
import json

from django.http import HttpResponse
from rest_framework.views import APIView

from payments.integrations.express.models import ExpressIntegrationConfig, ExpressWithdrawal
from payments.integrations.express.services import (
    ExpressError,
    balance_payload,
    cancel_order,
    create_order,
    create_payload,
    create_withdrawal,
    get_order,
    save_receipt,
    settings_payload,
    status_payload,
    withdrawal_list,
    withdrawal_payload,
)


def _error(text: str, status: int) -> HttpResponse:
    body = json.dumps({"result": "error", "text": text}, ensure_ascii=True)
    return HttpResponse(body, status=status, content_type="application/json")


def _json(payload, status: int = 200) -> HttpResponse:
    return HttpResponse(
        json.dumps(payload, ensure_ascii=True),
        status=status,
        content_type="application/json",
    )


class ExpressAPIView(APIView):
    authentication_classes = []
    permission_classes = []

    def handle_exception(self, exc):
        if isinstance(exc, ExpressError):
            return _error(exc.text, exc.status)
        return super().handle_exception(exc)

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        header = request.headers.get("Authorization") or ""
        token = header[7:].strip() if header.startswith("Bearer ") else ""
        if not token:
            raise ExpressError("Bearer token required", status=401)
        config = None
        for row in ExpressIntegrationConfig.objects.filter(active=True):
            stored = row.bearer_token or ""
            if len(stored) == len(token) and hmac.compare_digest(stored, token):
                config = row
                break
        if config is None:
            raise ExpressError("Invalid bearer token", status=401)
        request.express_config = config

    def _body(self) -> dict:
        raw = request_body(self.request)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ExpressError("body must be a JSON object") from exc
        if not isinstance(data, dict):
            raise ExpressError("body must be a JSON object")
        return data


def request_body(request) -> bytes:
    return request.body or b""


class PaymentSettingsView(ExpressAPIView):
    def get(self, request):
        return _json(settings_payload(request.express_config))


class BalanceView(ExpressAPIView):
    def get(self, request):
        return _json(balance_payload(request.express_config))


class ExchangeView(ExpressAPIView):
    def post(self, request):
        order = create_order(request.express_config, self._body())
        return _json(create_payload(order), status=200)


class ExchangeDetailView(ExpressAPIView):
    def get(self, request, order_id: str):
        return _json(status_payload(get_order(request.express_config, order_id)))


class ExchangeCancelView(ExpressAPIView):
    def post(self, request, order_id: str):
        order = cancel_order(get_order(request.express_config, order_id))
        return _json(status_payload(order))


class ExchangeReceiptView(ExpressAPIView):
    def post(self, request, order_id: str):
        order = get_order(request.express_config, order_id)
        upload = request.FILES.get("receipt_file")
        if upload is None:
            raise ExpressError("receipt_file is required")
        kind = str(request.POST.get("kind") or request.data.get("kind") or "")
        evidence = str(request.POST.get("evidence_request_id") or request.data.get("evidence_request_id") or "")
        receipt = save_receipt(order, upload, kind, evidence)
        return _json({"accepted": True, "file_id": str(receipt.id)})


class WithdrawalView(ExpressAPIView):
    def get(self, request):
        request_id = (request.GET.get("client_request_id") or "").strip().lower()
        if request_id:
            row = ExpressWithdrawal.objects.filter(
                config=request.express_config,
                client_request_id=request_id,
            ).first()
            if row is None:
                raise ExpressError("Withdrawal not found", status=404)
            return _json(withdrawal_payload(row))
        return _json(withdrawal_list(request.express_config))

    def post(self, request):
        row = create_withdrawal(request.express_config, self._body())
        return _json(withdrawal_payload(row))
