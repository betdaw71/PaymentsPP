import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Balance, Currency, PaymentDetailsGroup, PaymentSystem, Trader, TraderTeam
from basics.shell_enable_cryptohub_manual_mode import run


class EnableCryptohubManualModeTests(TestCase):
    def setUp(self):
        kzt = Currency.objects.create(name="Tenge", symbol="KZT")
        ps = PaymentSystem.objects.create(name="C2CKZT", currency=kzt, required_fields={})
        team = TraderTeam.objects.create(name="cryptohub")
        user = User.objects.create_user(username="cryptohub", password="x")
        self.trader = Trader.objects.create(
            user=user,
            team=team,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            currency=kzt,
            is_boss=True,
            manual_mode=False,
        )
        self.group = PaymentDetailsGroup.objects.create(
            trader=self.trader,
            payment_system=ps,
            currency=kzt,
            status=5,
            in_active=False,
            owner="cryptohub",
            work_type="by_card",
        )

    def test_apply_enables_manual_mode_and_revives_group(self):
        os.environ["APPLY"] = "1"
        os.environ["TRADER"] = "cryptohub"
        try:
            run()
        finally:
            os.environ["APPLY"] = "0"
        self.trader.refresh_from_db()
        self.group.refresh_from_db()
        self.assertTrue(self.trader.manual_mode)
        self.assertEqual(self.group.status, 1)
        self.assertTrue(self.group.in_active)
