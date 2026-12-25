from __future__ import annotations

import json

from django.http import HttpResponse
from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed, ParseError
from rest_framework.response import Response
from rest_framework.views import APIView

from payments.integrations.melbet.auth import MelbetIntegrationAuthentication, MelbetReportAuthentication
from payments.integrations.melbet.reports import (
    ReportError,
    allow_report_request,
    fetch_report_page,
    parse_page,
    parse_window,
    render_csv,
)
from payments.integrations.melbet.services import (
    MelbetServiceError,
    create_melbet_deposit,
    create_melbet_withdrawal,
    deposit_response,
    get_session_for_transaction,
    status_response,
    withdrawal_response,
)
from payments.models import PayIn
from payments.payin_trace import Direction, trace_log
from trade.utils import get_client_ip


def _error_response(message: str, code: int) -> Response:
    http_status = code if 400 <= code < 600 else status.HTTP_400_BAD_REQUEST
    return Response({"error": {"code": code, "message": message}}, status=http_status)


class MelbetAPIView(APIView):
    authentication_classes = [MelbetIntegrationAuthentication]
    permission_classes = []

    def handle_exception(self, exc):
        if isinstance(exc, AuthenticationFailed):
            return _error_response(str(exc.detail if hasattr(exc, "detail") else exc), 401)
        if isinstance(exc, ParseError):
            return _error_response("Bad request", 400)
        return super().handle_exception(exc)

    @property
    def melbet_config(self):
        return getattr(self.request, "melbet_config", None)

    def _parse_json_body(self) -> dict:
        if not self.request.body:
            return {}
        try:
            data = json.loads(self.request.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ParseError("Invalid JSON body") from exc
        if not isinstance(data, dict):
            raise ParseError("JSON body must be an object")
        return data


class MelbetDepositView(MelbetAPIView):
    """POST — create deposit (RedirectURL), Melbet spec v2.2."""

    def post(self, request):
        payload = self._parse_json_body()
        config = self.melbet_config
        order_id = str(payload.get("order_id") or "")
        import time

        started = time.monotonic()
        trace_log(
            merchant=config.merchant,
            merchant_order_id=order_id,
            direction=Direction.MERCHANT_REQUEST,
            body=payload,
            http_method="POST",
            url=request.path,
            note="melbet deposit",
        )
        try:
            pay_in = create_melbet_deposit(
                config,
                payload,
                client_ip=get_client_ip(request),
            )
        except MelbetServiceError as exc:
            pay_in = (
                PayIn.objects.filter(merchant=config.merchant, merchant_order_id=order_id)
                .order_by("-created_at")
                .first()
            )
            trace_log(
                pay_in=pay_in,
                merchant=config.merchant,
                merchant_order_id=order_id,
                direction=Direction.MERCHANT_RESPONSE,
                body={"error": {"code": exc.code, "message": str(exc)}},
                http_method="POST",
                url=request.path,
                status_code=exc.code,
                note="melbet deposit error",
            )
            if pay_in is not None:
                from payments.payin_trace import _store_merchant_response_ms

                _store_merchant_response_ms(pay_in, started)
            return _error_response(str(exc), exc.code)
        trace_log(
            pay_in=pay_in,
            direction=Direction.MERCHANT_RESPONSE,
            body=deposit_response(pay_in),
            http_method="POST",
            url=request.path,
            status_code=200,
            note="melbet deposit ok",
        )
        from payments.payin_trace import _store_merchant_response_ms

        _store_merchant_response_ms(pay_in, started)
        return Response(deposit_response(pay_in), status=status.HTTP_200_OK)


class MelbetWithdrawalView(MelbetAPIView):
    """POST — create withdrawal (host-to-host)."""

    def post(self, request):
        payload = self._parse_json_body()
        try:
            pay_out = create_melbet_withdrawal(
                self.melbet_config,
                payload,
                client_ip=get_client_ip(request),
            )
        except MelbetServiceError as exc:
            return _error_response(str(exc), exc.code)
        return Response(withdrawal_response(pay_out), status=status.HTTP_200_OK)


class MelbetReportView(MelbetAPIView):
    """GET report. Accepts only the report key, not the payment key."""

    authentication_classes = [MelbetReportAuthentication]

    def get(self, request):
        config = self.melbet_config
        if not allow_report_request(config.id):
            return _error_response("Too many requests", 429)
        params = request.query_params
        direction = (params.get("direction") or "").strip().lower()
        if direction and direction not in ("deposit", "withdrawal"):
            return _error_response("direction must be deposit or withdrawal", 400)
        fmt = (params.get("format") or "json").strip().lower()
        if fmt not in ("json", "csv"):
            return _error_response("format must be json or csv", 400)
        try:
            start, end = parse_window(params.get("date_from"), params.get("date_to"))
            page, limit = parse_page(params.get("page"), params.get("limit"))
        except ReportError as exc:
            return _error_response(str(exc), exc.code)
        total, rows = fetch_report_page(
            config,
            start,
            end,
            page=page,
            limit=limit,
            direction=direction or None,
        )
        if fmt == "csv":
            response = HttpResponse(render_csv(rows), content_type="text/csv; charset=utf-8")
            response["Content-Disposition"] = 'attachment; filename="transactions.csv"'
            response["X-Total-Count"] = str(total)
            response["X-Page"] = str(page)
            response["X-Limit"] = str(limit)
            return response
        return Response(
            {
                "date_from": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "date_to": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "page": page,
                "limit": limit,
                "count": total,
                "has_next": page * limit < total,
                "transactions": rows,
            },
            status=status.HTTP_200_OK,
        )


class MelbetTransactionStatusView(MelbetAPIView):
    """GET — transaction status by PSP transaction_id (PayIn/PayOut UUID)."""

    def get(self, request, transaction_id):
        session = get_session_for_transaction(self.melbet_config, str(transaction_id))
        if session is None:
            return _error_response("Not found", 404)
        try:
            body = status_response(session)
        except MelbetServiceError as exc:
            return _error_response(str(exc), exc.code)
        return Response(body, status=status.HTTP_200_OK)
