import io
import os
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Balance, Currency, PaymentSystem, TrafficType
from basics.shell_inspect_moonx_callbacks import run, sign_payload
from merchant.models import Merchant, MerchantSolution
from payments.models import APIKeys, PayIn, PayInStatus, PayInTraceLog
from payments.payin_trace import Direction
from trade.models import InOrder, InOrderStatus

PSB_ID = "54cad99e-e32d-4933-b312-55e4a4e83b89"
GPB_ID = "fdaccca7-4828-43d9-9f34-b2e0b374b8eb"


class InspectMoonxCallbacksTest(TestCase):
    def setUp(self):
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        self.psb = PaymentSystem.objects.create(
            name="PSB",
            currency=self.rub,
            required_fields={"phone": {}},
            usdt_exchange_rate=Decimal("90"),
        )
        self.gpb = PaymentSystem.objects.create(
            name="Gazprombank",
            currency=self.rub,
            required_fields={"phone": {}},
            usdt_exchange_rate=Decimal("90"),
        )
        user = User.objects.create_user(username="moonx", password="x")
        self.merchant = Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        self.key = APIKeys.objects.create(merchant=self.merchant, active=True)
        PayInStatus.objects.create(name="Success")
        PayInStatus.objects.create(name="Failed")
        traffic = TrafficType.objects.create(name="Standard")
        self.solution = MerchantSolution.objects.create(
            merchant=self.merchant,
            payment_system=self.psb,
            traffic=traffic,
            mdr_in=Decimal("6.5"),
        )
        InOrderStatus.objects.create(name="Completed")

    def tearDown(self):
        for name in ("APPLY", "ORDER_IDS", "SHARE_ID", "MERCHANT"):
            os.environ.pop(name, None)

    def _payin(self, pay_in_id, payment_system, *, status="Success"):
        order = InOrder.objects.create(
            status=InOrderStatus.objects.get(name="Completed"),
            amount=Decimal("100000.00"),
            usd_amount=Decimal("1000"),
            solution=self.solution,
            merchant_fee=Decimal("0"),
            trader_fee=Decimal("0"),
            agent_fee=Decimal("0"),
            arbitrage_comment="",
            pic="https://example.com/x",
        )
        return PayIn.objects.create(
            id=UUID(pay_in_id),
            amount=Decimal("100000.00"),
            currency=self.rub,
            payment_system=payment_system,
            merchant_order_id=f"mx-{pay_in_id[:8]}",
            callback_url="https://moonx.example/cb",
            status=PayInStatus.objects.get(name=status),
            merchant=self.merchant,
            order=order,
        )

    def _trace(self, pay_in, *, status_code, request, response):
        return PayInTraceLog.objects.create(
            pay_in=pay_in,
            merchant=self.merchant,
            merchant_order_id=pay_in.merchant_order_id,
            direction=Direction.MERCHANT_CALLBACK,
            http_method="POST",
            url=pay_in.callback_url,
            status_code=status_code,
            body={"request": request, "response_preview": response},
            note=f"status={request.get('status')}",
        )

    def _success_body(self, pay_in, timestamp=1718123456):
        return {
            "status": "Success",
            "id": str(pay_in.id),
            "order_id": pay_in.merchant_order_id,
            "amount": 100000.0,
            "currency": "RUB",
            "payment_system": pay_in.payment_system.name,
            "recalculated": False,
            "timestamp": timestamp,
        }

    def test_dry_run_prints_trace_and_signature_without_resend(self):
        psb = self._payin(PSB_ID, self.psb)
        gpb = self._payin(GPB_ID, self.gpb)
        body = self._success_body(psb)
        self._trace(psb, status_code=504, request=body, response="gateway timeout")
        self._trace(
            gpb,
            status_code=200,
            request=self._success_body(gpb, timestamp=1718123999),
            response="ok",
        )
        expected = self.key.sign_data(body)

        buf = io.StringIO()
        with patch("sys.stdout", buf), patch("payments.merchant_callback.requests.post") as post:
            run()

        out = buf.getvalue()
        self.assertIn("DRY-RUN", out)
        self.assertIn("http=504", out)
        self.assertIn("gateway timeout", out)
        self.assertIn("http=200", out)
        self.assertIn(f"Signature: {expected}", out)
        self.assertIn(PSB_ID, out)
        self.assertEqual(sign_payload(psb, body), expected)
        post.assert_not_called()
        self.assertEqual(PayInTraceLog.objects.filter(direction=Direction.MERCHANT_CALLBACK).count(), 2)

    def test_apply_resends_current_status_only(self):
        psb = self._payin(PSB_ID, self.psb)
        gpb = self._payin(GPB_ID, self.gpb)
        os.environ["APPLY"] = "1"

        class Resp:
            status_code = 200
            text = "accepted"

        with patch("payments.merchant_callback.requests.post", return_value=Resp()) as post:
            with self.captureOnCommitCallbacks(execute=True):
                run()

        self.assertEqual(post.call_count, 2)
        urls = {call.args[0] for call in post.call_args_list}
        self.assertEqual(urls, {"https://moonx.example/cb"})
        for call in post.call_args_list:
            self.assertEqual(call.kwargs["json"]["status"], "Success")
            self.assertIn("Signature", call.kwargs["headers"])
        psb.refresh_from_db()
        gpb.refresh_from_db()
        self.assertEqual(psb.status.name, "Success")
        self.assertEqual(gpb.status.name, "Success")
        self.assertEqual(
            PayInTraceLog.objects.filter(direction=Direction.MERCHANT_CALLBACK).count(),
            2,
        )

    def test_missing_trace_says_callback_was_not_logged(self):
        self._payin(PSB_ID, self.psb)
        self._payin(GPB_ID, self.gpb)
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            run()
        out = buf.getvalue()
        self.assertIn("колбэк в PayInTraceLog не найден", out)
        self.assertIn("source=reconstructed now", out)

    def test_refuses_other_merchant(self):
        other_user = User.objects.create_user(username="other", password="x")
        other = Merchant.objects.create(
            user=other_user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        pay_in = self._payin(PSB_ID, self.psb)
        pay_in.merchant = other
        pay_in.save(update_fields=["merchant"])
        self._payin(GPB_ID, self.gpb)
        os.environ["APPLY"] = "1"
        buf = io.StringIO()

        class Resp:
            status_code = 200
            text = "accepted"

        with patch("sys.stdout", buf), patch("payments.merchant_callback.requests.post", return_value=Resp()) as post:
            with self.captureOnCommitCallbacks(execute=True):
                run()
        self.assertIn("expected moonx", buf.getvalue())
        self.assertEqual(post.call_count, 1)
