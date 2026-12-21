import os
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Balance, Trader, TraderTeam
from basics.shell_moonx_go_live import run
from merchant.models import Merchant


class MoonxGoLiveTest(TestCase):
    def setUp(self):
        moonx_user = User.objects.create_user(username="moonx", password="x")
        self.merchant = Merchant.objects.create(
            user=moonx_user,
            balance=Balance.objects.create(type=0, amount=Decimal("815.01")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("12.00")),
            rolling_reserve=Decimal("40.00"),
        )
        other_user = User.objects.create_user(username="otherbank", password="x")
        self.other = Merchant.objects.create(
            user=other_user,
            balance=Balance.objects.create(type=0, amount=Decimal("50.00")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        team = TraderTeam.objects.create(name="moonx-test")
        trader_user = User.objects.create_user(username="moonx_test", password="x")
        self.trader = Trader.objects.create(
            user=trader_user,
            team=team,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("-30.00")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("5.00")),
        )

    def tearDown(self):
        os.environ.pop("APPLY", None)

    def test_dry_run_leaves_balances(self):
        with patch.dict(os.environ, {"APPLY": "0"}, clear=False), patch(
            "basics.shell_moonx_go_live.disable_test_requisites"
        ) as disable:
            run()
        disable.assert_called_once()
        self.merchant.balance.refresh_from_db()
        self.trader.balance_usdt.refresh_from_db()
        self.assertEqual(self.merchant.balance.amount, Decimal("815.01"))
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("-30.00"))

    def test_apply_zeros_moonx_and_test_trader_only(self):
        with patch.dict(os.environ, {"APPLY": "1"}, clear=False), patch(
            "basics.shell_moonx_go_live.disable_test_requisites"
        ) as disable:
            run()
        disable.assert_called_once()
        self.merchant.refresh_from_db()
        self.merchant.balance.refresh_from_db()
        self.merchant.frozen_balance.refresh_from_db()
        self.trader.balance_usdt.refresh_from_db()
        self.trader.frozen_balance_usdt.refresh_from_db()
        self.other.balance.refresh_from_db()
        self.assertEqual(self.merchant.balance.amount, Decimal("0.00"))
        self.assertEqual(self.merchant.frozen_balance.amount, Decimal("0.00"))
        self.assertEqual(self.merchant.rolling_reserve, Decimal("0.00"))
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("0.00"))
        self.assertEqual(self.trader.frozen_balance_usdt.amount, Decimal("0.00"))
        self.assertEqual(self.other.balance.amount, Decimal("50.00"))
