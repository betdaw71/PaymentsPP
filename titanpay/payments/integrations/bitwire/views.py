from __future__ import annotations

import json

from rest_framework.exceptions import AuthenticationFailed, ParseError
from rest_framework.response import Response
from rest_framework.views import APIView

from payments.integrations.bitwire.auth import BitwireAuthError, authenticate_request, issue_token
from payments.integrations.bitwire.services import (
    BitwireServiceError,
    attach_receipt,
    cancel_order,
    create_deposit,
    create_payout,
    receipts_from_request,
)
from payments.merchant_balance import merchant_balance_payload


def _error(message: str, code: int) -> Response:
    http = code if 400 <= code < 600 else 400
    return Response({"error": message}, status=http)


class BitwireSignInView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            return _error("Invalid JSON body", 400)
        if not isinstance(payload, dict):
            return _error("JSON body must be an object", 400)
        try:
            token, expires = issue_token(str(payload.get("email") or ""), str(payload.get("password") or ""))
        except BitwireAuthError as exc:
            return _error(str(exc), exc.code)
        return Response({"token": token, "dateTimeExpires": expires})


class BitwireAPIView(APIView):
    authentication_classes = []
    permission_classes = []

    def handle_exception(self, exc):
        if isinstance(exc, AuthenticationFailed):
            detail = exc.detail if hasattr(exc, "detail") else exc
            return _error(str(detail), 401)
        if isinstance(exc, ParseError):
            return _error("Invalid JSON body", 400)
        if isinstance(exc, BitwireServiceError):
            return _error(str(exc), exc.code)
        return super().handle_exception(exc)

    def signed_value(self, request, **kwargs) -> str:
        raise NotImplementedError

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        self.bitwire_config = authenticate_request(request, signed_value=self.signed_value(request, **kwargs))


class BitwireDepositView(BitwireAPIView):
    def signed_value(self, request, **kwargs) -> str:
        payload = request.data if isinstance(request.data, dict) else {}
        return str(payload.get("internalId") or "")

    def post(self, request):
        if not isinstance(request.data, dict):
            return _error("JSON body must be an object", 400)
        return Response(create_deposit(self.bitwire_config, request.data))


class BitwirePayoutView(BitwireAPIView):
    def signed_value(self, request, **kwargs) -> str:
        payload = request.data if isinstance(request.data, dict) else {}
        return str(payload.get("internalId") or "")

    def post(self, request):
        if not isinstance(request.data, dict):
            return _error("JSON body must be an object", 400)
        return Response(create_payout(self.bitwire_config, request.data))


class BitwireBalanceView(BitwireAPIView):
    def signed_value(self, request, **kwargs) -> str:
        return (request.headers.get("X-Api-Key") or "").strip()

    def get(self, request):
        payload = merchant_balance_payload(self.bitwire_config.merchant)
        return Response({"balance": payload["amount"]})


class BitwireCancelView(BitwireAPIView):
    def signed_value(self, request, **kwargs) -> str:
        return str(kwargs.get("order_id") or "")

    def post(self, request, order_id):
        cancel_order(self.bitwire_config, order_id)
        return Response(status=200)


class BitwireAddFileView(BitwireAPIView):
    def signed_value(self, request, **kwargs) -> str:
        return str(kwargs.get("order_id") or "")

    def post(self, request, order_id):
        attach_receipt(self.bitwire_config, order_id, receipts_from_request(request))
        return Response(status=200)
