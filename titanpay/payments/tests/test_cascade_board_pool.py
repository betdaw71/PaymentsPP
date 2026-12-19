from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Balance, Currency, PaymentSystem, Trader, TraderTeam, TraderTeamRates
from payments.cascade_board import board


class CascadeBoardRatesOnlyTeamTests(TestCase):
    def setUp(self):
        self.kzt = Currency.objects.create(name="Tenge", symbol="KZT")
        self.ps = PaymentSystem.objects.create(name="C2CKZT", currency=self.kzt, required_fields={}, in_on=True)
        self.team = TraderTeam.objects.create(name="cryptohub", rate_in=Decimal("2"), rate_out=Decimal("2"))
        user = User.objects.create_user(username="cryptohub", password="x")
        Trader.objects.create(
            user=user,
            team=self.team,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            currency=self.kzt,
            is_boss=True,
        )
        TraderTeamRates.objects.create(
            team=self.team,
            payment_system=self.ps,
            mdr_in=Decimal("2"),
            mdr_out=Decimal("2"),
            xe_markup=Decimal("1.01"),
        )

    def test_rates_only_team_appears_in_pool(self):
        data = board(ps_id=str(self.ps.id), currency="KZT")
        pool_names = {row["username"] for row in data["pool"]}
        self.assertIn("cryptohub", pool_names)
        row = next(item for item in data["pool"] if item["username"] == "cryptohub")
        self.assertEqual(row["kind"], "team")
        self.assertEqual(row["rate"], "2.00")
        self.assertFalse(row["active"])
