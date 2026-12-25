import os
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Balance, Trader, TraderTeam
from basics.shell_set_pipay_express_balances import run
from merchant.models import Merchant


class SetPipayExpressBalancesTest(TestCase):
    def setUp(self):
        team = TraderTeam.objects.create(name="pipay-balance")
        pipay_user = User.objects.create_user(username="pipay", password="x")
        self.trader = Trader.objects.create(
            user=pipay_user,
            team=team,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("250.00")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        express_user = User.objects.create_user(username="express", password="x")
        self.merchant = Merchant.objects.create(
            user=express_user,
            balance=Balance.objects.create(type=0, amount=Decimal("40.00")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )

    def test_dry_run_leaves_balances(self):
        with patch.dict(os.environ, {"APPLY": "0"}, clear=False):
            run()
        self.trader.balance_usdt.refresh_from_db()
        self.merchant.balance.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("250.00"))
        self.assertEqual(self.merchant.balance.amount, Decimal("40.00"))

    def test_apply_sets_pipay_zero_and_express_minus_thousand(self):
        with patch.dict(os.environ, {"APPLY": "1"}, clear=False):
            run()
        self.trader.balance_usdt.refresh_from_db()
        self.merchant.balance.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("0.00"))
        self.assertEqual(self.merchant.balance.amount, Decimal("-1000.00"))
