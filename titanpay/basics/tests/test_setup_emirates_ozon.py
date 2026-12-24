import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Balance, Currency, PaymentSystem, TrafficType
from basics.shell_setup_emirates_ozon import run
from merchant.models import Merchant, MerchantSolution


class EmiratesOzonSetupTest(TestCase):
    def setUp(self):
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        self.traffic = TrafficType.objects.create(name="Standard")
        self.ozon = PaymentSystem.objects.create(
            name="Ozon",
            currency=self.rub,
            required_fields={"phone": {}},
            usdt_exchange_rate=Decimal("90"),
            in_on=True,
        )
        self.psb = PaymentSystem.objects.create(
            name="PSB",
            currency=self.rub,
            required_fields={"phone": {}},
            usdt_exchange_rate=Decimal("90"),
            in_on=True,
        )
        user = User.objects.create_user(username="emirates", password="KeepPass1")
        self.merchant = Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        MerchantSolution.objects.create(
            merchant=self.merchant,
            payment_system=self.psb,
            traffic=self.traffic,
            ftd=False,
            status=1,
            mdr_in=Decimal("7.5"),
            mdr_out=Decimal("7.5"),
            min_limit_in=Decimal("100"),
            max_limit_in=Decimal("500000"),
        )

    def tearDown(self):
        os.environ.pop("APPLY", None)

    def test_dry_run_creates_nothing(self):
        os.environ.pop("APPLY", None)
        self.assertEqual(run(), {})
        self.assertFalse(
            MerchantSolution.objects.filter(merchant=self.merchant, payment_system=self.ozon).exists()
        )

    def test_apply_adds_ozon_without_changing_psb(self):
        os.environ["APPLY"] = "1"
        result = run()
        self.assertEqual(result["mdr"], "10.5")
        solutions = MerchantSolution.objects.filter(
            merchant=self.merchant,
            payment_system=self.ozon,
            status=1,
        )
        self.assertEqual(solutions.count(), 2)
        self.assertEqual(set(solutions.values_list("ftd", flat=True)), {False, True})
        for sol in solutions:
            self.assertEqual(sol.mdr_in, Decimal("10.5"))
            self.assertEqual(sol.mdr_out, Decimal("10.5"))
            self.assertEqual(sol.min_limit_in, Decimal("100"))
            self.assertEqual(sol.max_limit_in, Decimal("150000"))
        psb = MerchantSolution.objects.get(merchant=self.merchant, payment_system=self.psb, ftd=False)
        self.assertEqual(psb.mdr_in, Decimal("7.5"))
        self.assertEqual(psb.max_limit_in, Decimal("500000"))
        self.assertTrue(self.merchant.payment_systems.filter(pk=self.ozon.pk).exists())
        self.assertTrue(User.objects.get(username="emirates").check_password("KeepPass1"))
