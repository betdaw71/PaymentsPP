import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Balance, Trader, TraderTeam
from basics.shell_move_balance_to_insurance import run


class MoveBalanceToInsuranceTests(TestCase):
    def setUp(self):
        self.team = TraderTeam.objects.create(
            name="cryptohub",
            insurance_deposit=Decimal("50.00"),
        )
        user = User.objects.create_user(username="cryptohub", password="x")
        working = Balance.objects.create(type=0, amount=Decimal("500.00"))
        frozen = Balance.objects.create(type=1, amount=Decimal("0"))
        Balance.objects.create(type=3, amount=Decimal("0"))
        self.trader = Trader.objects.create(
            user=user,
            team=self.team,
            balance_usdt=working,
            frozen_balance_usdt=frozen,
            is_boss=True,
        )

    def test_dry_run_does_not_change_balances(self):
        os.environ.pop("APPLY", None)
        os.environ["TRADER"] = "cryptohub"
        os.environ["AMOUNT"] = "300"
        run()
        self.trader.balance_usdt.refresh_from_db()
        self.team.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("500.00"))
        self.assertEqual(self.team.insurance_deposit, Decimal("50.00"))

    def test_apply_moves_working_to_insurance(self):
        os.environ["APPLY"] = "1"
        os.environ["TRADER"] = "cryptohub"
        os.environ["AMOUNT"] = "300"
        try:
            run()
        finally:
            os.environ["APPLY"] = "0"
        self.trader.balance_usdt.refresh_from_db()
        self.team.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("200.00"))
        self.assertEqual(self.team.insurance_deposit, Decimal("350.00"))

    def test_apply_refuses_when_not_enough_working(self):
        os.environ["APPLY"] = "1"
        os.environ["TRADER"] = "cryptohub"
        os.environ["AMOUNT"] = "9999"
        try:
            with self.assertRaises(SystemExit):
                run()
        finally:
            os.environ["APPLY"] = "0"
        self.trader.balance_usdt.refresh_from_db()
        self.team.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("500.00"))
        self.assertEqual(self.team.insurance_deposit, Decimal("50.00"))
