import os
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Balance
from basics.shell_set_pipaym_rolling import run
from merchant.models import Merchant


class SetPipaymRollingTest(TestCase):
    def setUp(self):
        user = User.objects.create_user(username="pipaym", password="x")
        self.merchant = Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
            rolling_reserve=Decimal("0"),
        )

    def test_dry_run_leaves_rolling_reserve(self):
        with patch.dict(os.environ, {"APPLY": "0"}, clear=False):
            run()
        self.merchant.refresh_from_db()
        self.assertEqual(self.merchant.rolling_reserve, Decimal("0.00"))

    def test_apply_sets_rolling_reserve_to_thousand(self):
        with patch.dict(os.environ, {"APPLY": "1"}, clear=False):
            run()
        self.merchant.refresh_from_db()
        self.assertEqual(self.merchant.rolling_reserve, Decimal("1000.00"))
