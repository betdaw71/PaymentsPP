import os
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import (
    Balance,
    Currency,
    PaymentDetails,
    PaymentDetailsGroup,
    PaymentSystem,
    Trader,
    TraderTeam,
    TraderTeamRates,
    TrafficType,
)
from basics.shell_payscrow_test_success_refund import run
from merchant.models import Merchant, MerchantSolution
from payments.models import PayIn, PayInStatus
from trade.models import InOrder, InOrderStatus, Transaction, TransactionType

SUCCESS_ID = "7b116b17-250d-444a-b9e6-10cdaa09faa2"
RECALC_ID = "263a9c84-ce4f-4e87-b7be-ddd1398f7b07"


class PayscrowTestSuccessRefundTest(TestCase):
    def setUp(self):
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        traffic = TrafficType.objects.create(name="Standard")
        self.ps = PaymentSystem.objects.create(
            name="PSB",
            currency=self.rub,
            required_fields={"phone": {}},
            usdt_exchange_rate=Decimal("100"),
        )
        team = TraderTeam.objects.create(name="mnotka")
        TraderTeamRates.objects.create(
            team=team,
            payment_system=self.ps,
            mdr_in=Decimal("4"),
            mdr_out=Decimal("4"),
        )
        user = User.objects.create_user(username="mnotka", password="x")
        self.trader = Trader.objects.create(
            user=user,
            team=team,
            currency=self.rub,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("50")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        group = PaymentDetailsGroup.objects.create(
            trader=self.trader,
            currency=self.rub,
            payment_system=self.ps,
            status=1,
            in_active=True,
            work_type="by_card",
            owner="M",
            bank_name="Vasl Bank",
        )
        self.detail = PaymentDetails.objects.create(
            group=group,
            status=1,
            phone="+992900000001",
            deposit_number="00000000000000000011",
            bank_name="Vasl Bank",
        )
        merch_user = User.objects.create_user(username="payscrow", password="x")
        self.merchant = Merchant.objects.create(
            user=merch_user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        self.solution = MerchantSolution.objects.create(
            merchant=self.merchant,
            payment_system=self.ps,
            traffic=traffic,
            mdr_in=Decimal("7"),
        )
        for name in ("New", "Expired", "Completed"):
            InOrderStatus.objects.create(name=name)
        for name in ("New", "Failed", "Success"):
            PayInStatus.objects.create(name=name)
        for name in ("Freeze", "Charge", "Deposit"):
            TransactionType.objects.create(name=name)
        Balance.objects.create(type=2, amount=Decimal("0"))
        Balance.objects.create(type=3, amount=Decimal("0"))

    def tearDown(self):
        for key in ("APPLY", "ORDER_ID", "NEW_AMOUNT", "SEND_CALLBACK"):
            os.environ.pop(key, None)

    def _order(self, pay_in_id, *, status, pay_status, frozen):
        order = InOrder.objects.create(
            status=InOrderStatus.objects.get(name=status),
            amount=Decimal("1000"),
            usd_amount=Decimal("10"),
            solution=self.solution,
            payment_details=self.detail,
            merchant_fee=Decimal("0.70"),
            trader_fee=Decimal("0.40"),
            agent_fee=Decimal("0"),
            arbitrage_comment="",
            pic="https://example.com/x",
        )
        pay_in = PayIn.objects.create(
            id=pay_in_id,
            amount=Decimal("1000"),
            currency=self.rub,
            payment_system=self.ps,
            merchant_order_id=f"m-{pay_in_id[:8]}",
            callback_url="https://example.com/cb",
            status=PayInStatus.objects.get(name=pay_status),
            merchant=self.merchant,
            order=order,
        )
        if frozen:
            Transaction.create(
                _from=self.trader.balance_usdt,
                _to=self.trader.frozen_balance_usdt,
                value=Decimal("10"),
                _transaction_type=TransactionType.objects.get(name="Freeze"),
                _linked_in_order=order,
                _comment="New in-order received",
            )
        return pay_in, order

    def test_dry_run_does_not_complete(self):
        pay_in, order = self._order(SUCCESS_ID, status="New", pay_status="New", frozen=True)
        os.environ["ORDER_ID"] = SUCCESS_ID
        run()
        order.refresh_from_db()
        pay_in.refresh_from_db()
        self.assertEqual(order.status.name, "New")
        self.assertEqual(pay_in.status.name, "New")
        self.trader.balance_usdt.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("40"))

    def test_success_refunds_mnotka_and_keeps_merchant_credit(self):
        pay_in, order = self._order(SUCCESS_ID, status="New", pay_status="New", frozen=True)
        os.environ["ORDER_ID"] = SUCCESS_ID
        os.environ["APPLY"] = "1"
        os.environ["SEND_CALLBACK"] = "0"
        with patch("payments.models.PayIn.send_callback", return_value=200):
            run()
        order.refresh_from_db()
        pay_in.refresh_from_db()
        self.trader.balance_usdt.refresh_from_db()
        self.trader.frozen_balance_usdt.refresh_from_db()
        self.merchant.balance.refresh_from_db()
        self.assertEqual(order.status.name, "Completed")
        self.assertEqual(pay_in.status.name, "Success")
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("50"))
        self.assertEqual(self.trader.frozen_balance_usdt.amount, Decimal("0"))
        self.assertEqual(self.merchant.balance.amount, Decimal("9.30"))

        run()
        self.trader.balance_usdt.refresh_from_db()
        self.merchant.balance.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("50"))
        self.assertEqual(self.merchant.balance.amount, Decimal("9.30"))

    def test_second_order_requires_new_amount(self):
        self._order(RECALC_ID, status="Expired", pay_status="Failed", frozen=False)
        os.environ["ORDER_ID"] = RECALC_ID
        with self.assertRaises(SystemExit):
            run()

    def test_expired_order_recalculates_and_refunds_mnotka(self):
        pay_in, order = self._order(RECALC_ID, status="Expired", pay_status="Failed", frozen=False)
        os.environ["ORDER_ID"] = RECALC_ID
        os.environ["NEW_AMOUNT"] = "900"
        os.environ["APPLY"] = "1"
        os.environ["SEND_CALLBACK"] = "0"
        with patch("payments.models.PayIn.send_callback", return_value=200):
            run()
        order.refresh_from_db()
        pay_in.refresh_from_db()
        self.trader.balance_usdt.refresh_from_db()
        self.trader.frozen_balance_usdt.refresh_from_db()
        self.merchant.balance.refresh_from_db()
        self.assertEqual(order.status.name, "Completed")
        self.assertEqual(pay_in.status.name, "Success")
        self.assertEqual(pay_in.amount, Decimal("900.00"))
        self.assertTrue(pay_in.recalculated)
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("50"))
        self.assertEqual(self.trader.frozen_balance_usdt.amount, Decimal("0"))
        self.assertGreater(self.merchant.balance.amount, Decimal("0"))
