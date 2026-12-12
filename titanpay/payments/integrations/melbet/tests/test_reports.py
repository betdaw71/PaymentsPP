"""Read-only Melbet report: separate key, fiat commission, 31-day window."""
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.test import SimpleTestCase
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIRequestFactory

from payments.integrations.melbet.auth import (
    MelbetIntegrationAuthentication,
    MelbetReportAuthentication,
)
from payments.integrations.melbet.models import MelbetIntegrationConfig
from payments.integrations.melbet.reports import (
    commission_in_operation_currency,
    csv_cell,
    parse_window,
    render_csv,
    report_row,
)
from payments.integrations.melbet.views import MelbetReportView


def _order(*, fee, mdr_in, fiat, amount="10000.00"):
    merchant = SimpleNamespace(user=SimpleNamespace(username="melbet" if fiat else "other"))
    payment_system = SimpleNamespace(name="C2CKZT" if fiat else "Sber", currency=SimpleNamespace(symbol="KZT"))
    solution = SimpleNamespace(
        merchant=merchant,
        payment_system=payment_system,
        mdr_in=Decimal(mdr_in),
        mdr_out=Decimal("3"),
    )
    return SimpleNamespace(solution=solution, solution_id=uuid4(), merchant_fee=Decimal(fee), amount=Decimal(amount))


class ReportMathTest(SimpleTestCase):
    @patch("payments.integrations.melbet.reports.uses_melbet_fiat_settlement", return_value=True)
    def test_fiat_fee_is_the_stored_operation_fee(self, _fiat):
        order = _order(fee="800.00", mdr_in="11", fiat=True)
        self.assertEqual(
            commission_in_operation_currency(order, direction="deposit", amount=Decimal("10000")),
            Decimal("800.00"),
        )

    @patch("payments.integrations.melbet.reports.uses_melbet_fiat_settlement", return_value=False)
    def test_non_fiat_fee_is_percent_of_amount_not_settlement_unit(self, _fiat):
        order = _order(fee="1.50", mdr_in="8", fiat=False, amount="1000")
        self.assertEqual(
            commission_in_operation_currency(order, direction="deposit", amount=Decimal("1000")),
            Decimal("80.00"),
        )

    def test_row_has_no_rate_or_requisites(self):
        pay_id = uuid4()
        pay = SimpleNamespace(
            id=pay_id,
            amount=Decimal("5000.00"),
            currency_id=1,
            currency=SimpleNamespace(symbol="KZT"),
            status_id=1,
            status=SimpleNamespace(name="Success"),
            order=None,
        )
        session = SimpleNamespace(
            pay_in_id=pay_id,
            pay_in=pay,
            pay_out_id=None,
            pay_out=None,
            order_id="ord-1",
            melbet_method="card2card_kzt",
            account_number="4111111111111111",
            created_at=datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
        )
        row = report_row(session)
        self.assertEqual(row["direction"], "deposit")
        self.assertEqual(row["status"], "SUCCESS")
        self.assertEqual(row["commission"], "0.00")
        self.assertNotIn("account_number", row)
        self.assertNotIn("rate", row)
        self.assertNotIn("usd_amount", row)
        self.assertTrue(set(row) <= {
            "transaction_id", "order_id", "direction", "created_at", "amount",
            "currency", "status", "commission", "commission_currency", "method",
        })

    def test_period_over_31_days_is_rejected(self):
        with self.assertRaises(Exception) as ctx:
            parse_window("2026-01-01", "2026-02-02")
        self.assertIn("31", str(ctx.exception))

    def test_calendar_month_is_accepted(self):
        start, end = parse_window("2026-12-01", "2026-12-31")
        self.assertEqual(start, datetime(2026, 12, 1, tzinfo=timezone.utc))
        self.assertLess(end, datetime(2027, 1, 1, tzinfo=timezone.utc))

    def test_csv_escapes_formula(self):
        self.assertTrue(csv_cell("=cmd").startswith("'"))
        text = render_csv([{
            "transaction_id": "1",
            "order_id": "=1+1",
            "direction": "deposit",
            "created_at": "2026-12-01T00:00:00Z",
            "amount": "10.00",
            "currency": "KZT",
            "status": "SUCCESS",
            "commission": "1.00",
            "commission_currency": "KZT",
            "method": "card",
        }])
        self.assertIn("'=1+1", text)
        self.assertIn("commission_currency", text.splitlines()[0])


class ReportAuthSplitTest(SimpleTestCase):
    def _request(self):
        request = APIRequestFactory().get("/")
        request.META["HTTP_X_API_KEY"] = "the-key"
        request.META["HTTP_X_SIGNATURE"] = "sig"
        return request

    @patch("payments.integrations.melbet.auth.MelbetIntegrationConfig.objects")
    def test_payment_key_is_not_the_report_key(self, objects):
        objects.select_related.return_value.get.side_effect = MelbetIntegrationConfig.DoesNotExist
        with self.assertRaises(AuthenticationFailed):
            MelbetIntegrationAuthentication().authenticate(self._request())
        self.assertEqual(
            objects.select_related.return_value.get.call_args.kwargs,
            {"public_key": "the-key", "active": True},
        )

    @patch("payments.integrations.melbet.auth.MelbetIntegrationConfig.objects")
    def test_report_key_lookup(self, objects):
        objects.select_related.return_value.get.side_effect = MelbetIntegrationConfig.DoesNotExist
        with self.assertRaises(AuthenticationFailed):
            MelbetReportAuthentication().authenticate(self._request())
        self.assertEqual(
            objects.select_related.return_value.get.call_args.kwargs,
            {"report_public_key": "the-key", "report_active": True},
        )


class ReportViewTest(SimpleTestCase):
    def _auth(self, request):
        request.melbet_config = SimpleNamespace(id="cfg-1")
        return (SimpleNamespace(is_authenticated=True, pk=1), None)

    def test_long_period_is_400(self):
        request = APIRequestFactory().get(
            "/api/v1/integrations/melbet/reports/transactions/",
            {"date_from": "2026-01-01", "date_to": "2026-03-01"},
        )
        with patch.object(MelbetReportAuthentication, "authenticate", self._auth):
            response = MelbetReportView.as_view()(request)
        self.assertEqual(response.status_code, 400)
        self.assertIn("31", response.data["error"]["message"])

    @patch("payments.integrations.melbet.views.fetch_report_page", return_value=(1, [{"transaction_id": "t"}]))
    def test_json_page(self, _fetch):
        request = APIRequestFactory().get(
            "/api/v1/integrations/melbet/reports/transactions/",
            {"date_from": "2026-12-01", "date_to": "2026-12-07", "limit": "100"},
        )
        with patch.object(MelbetReportAuthentication, "authenticate", self._auth):
            response = MelbetReportView.as_view()(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["transactions"][0]["transaction_id"], "t")
        self.assertFalse(response.data["has_next"])
