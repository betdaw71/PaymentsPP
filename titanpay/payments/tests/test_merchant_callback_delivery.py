from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.db import transaction
from django.test import TestCase
from django.utils import timezone

from basics.models import Balance, Currency, PaymentSystem, TrafficType
from merchant.models import Merchant, MerchantSolution
from payments.merchant_callback import retry_due_merchant_callbacks
from payments.models import APIKeys, MerchantCallbackRetry, PayIn, PayInStatus, PayInTraceLog
from payments.payin_trace import Direction
from trade.models import InOrder, InOrderStatus


class MerchantCallbackDeliveryTest(TestCase):
    def setUp(self):
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        self.ps = PaymentSystem.objects.create(
            name="PSB",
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
        APIKeys.objects.create(merchant=self.merchant, active=True)
        self.success = PayInStatus.objects.create(name="Success")
        self.new = PayInStatus.objects.create(name="New")
        traffic = TrafficType.objects.create(name="Standard")
        self.solution = MerchantSolution.objects.create(
            merchant=self.merchant,
            payment_system=self.ps,
            traffic=traffic,
            mdr_in=Decimal("6.5"),
        )
        self.completed = InOrderStatus.objects.create(name="Completed")

    def _payin(self, status):
        order = InOrder.objects.create(
            status=self.completed,
            amount=Decimal("1000"),
            usd_amount=Decimal("10"),
            solution=self.solution,
            merchant_fee=Decimal("0"),
            trader_fee=Decimal("0"),
            agent_fee=Decimal("0"),
            arbitrage_comment="",
            pic="https://example.com/x",
        )
        return PayIn.objects.create(
            id=uuid4(),
            amount=Decimal("1000"),
            currency=self.rub,
            payment_system=self.ps,
            merchant_order_id="mx-cb",
            callback_url="https://moonx.example/cb",
            status=status,
            merchant=self.merchant,
            order=order,
        )

    def test_callback_waits_until_status_commit(self):
        pay_in = self._payin(self.new)

        class Resp:
            status_code = 200
            text = "ok"

        with patch("payments.merchant_callback.requests.post", return_value=Resp()) as post:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                with transaction.atomic():
                    pay_in.success()
                    self.assertEqual(post.call_count, 0)
                    pay_in.refresh_from_db()
                    self.assertEqual(pay_in.status.name, "Success")
            self.assertEqual(len(callbacks), 1)
            self.assertEqual(post.call_count, 1)
            self.assertEqual(post.call_args.kwargs["json"]["status"], "Success")

    def test_non_2xx_is_retried_after_fast_attempt(self):
        pay_in = self._payin(self.success)

        class Fail:
            status_code = 500
            text = "still New"

        class Ok:
            status_code = 200
            text = "ok"

        with patch("payments.merchant_callback.time.sleep"), patch(
            "payments.merchant_callback.requests.post", side_effect=[Fail(), Fail()]
        ):
            with self.captureOnCommitCallbacks(execute=True):
                pay_in.send_callback({"status": "Success"})

        retry = MerchantCallbackRetry.objects.get(pay_in=pay_in)
        self.assertFalse(retry.done)
        self.assertEqual(retry.attempts, 2)
        self.assertEqual(retry.last_status_code, 500)
        self.assertEqual(
            PayInTraceLog.objects.filter(pay_in=pay_in, direction=Direction.MERCHANT_CALLBACK).count(),
            2,
        )

        retry.next_attempt_at = timezone.now()
        retry.save(update_fields=["next_attempt_at"])
        with patch("payments.merchant_callback.requests.post", return_value=Ok()) as post:
            sent = retry_due_merchant_callbacks()
        self.assertEqual(sent, 1)
        self.assertEqual(post.call_count, 1)
        retry.refresh_from_db()
        self.assertTrue(retry.done)
