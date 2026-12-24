import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Balance, Currency, PaymentSystem, TrafficType
from basics.shell_setup_whitelist_methods import run
from merchant.models import Merchant, MerchantGeoMdr, MerchantSolution
from merchant.tiered_mdr import effective_mdr_in, merchant_payin_fee


class WhitelistMethodsSetupTest(TestCase):
    def setUp(self):
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        TrafficType.objects.create(name="Standard")
        for name in ("PSB", "Uralsib", "Gazprombank", "Ozon", "TBank"):
            PaymentSystem.objects.create(
                name=name,
                currency=self.rub,
                required_fields={"phone": {}},
                usdt_exchange_rate=Decimal("90"),
                in_on=True,
            )
        user = User.objects.create_user(username="whitelist", password="KeepPass1")
        self.merchant = Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        tbank = PaymentSystem.objects.get(name="TBank")
        traffic = TrafficType.objects.get(name="Standard")
        MerchantSolution.objects.create(
            merchant=self.merchant,
            payment_system=tbank,
            traffic=traffic,
            ftd=False,
            status=1,
            mdr_in=Decimal("12"),
            mdr_out=Decimal("12"),
            min_limit_in=Decimal("1000"),
            max_limit_in=Decimal("150000"),
        )

    def tearDown(self):
        os.environ.pop("APPLY", None)
        os.environ.pop("WHITELIST_USERNAME", None)

    def test_dry_run_changes_nothing(self):
        os.environ.pop("APPLY", None)
        self.assertEqual(run(), {})
        self.assertFalse(
            MerchantSolution.objects.filter(merchant=self.merchant, payment_system__name="PSB").exists()
        )
        self.assertFalse(MerchantGeoMdr.objects.filter(merchant=self.merchant).exists())

    def test_apply_sets_rates_limits_and_both_traffic_kinds(self):
        os.environ["APPLY"] = "1"
        run()
        user = User.objects.get(username="whitelist")
        self.assertTrue(user.check_password("KeepPass1"))

        for name in ("PSB", "Uralsib", "Gazprombank"):
            sols = MerchantSolution.objects.filter(
                merchant=self.merchant, payment_system__name=name, status=1
            )
            self.assertEqual(sols.count(), 2)
            self.assertEqual(set(sols.values_list("ftd", flat=True)), {False, True})
            for sol in sols:
                self.assertEqual(sol.mdr_in, Decimal("8"))
                self.assertEqual(sol.min_limit_in, Decimal("100"))
                self.assertEqual(sol.max_limit_in, Decimal("500000"))

        ozon = MerchantSolution.objects.filter(
            merchant=self.merchant, payment_system__name="Ozon", status=1
        )
        self.assertEqual(ozon.count(), 2)
        for sol in ozon:
            self.assertEqual(sol.mdr_in, Decimal("11.5"))
            self.assertEqual(sol.min_limit_in, Decimal("100"))
            self.assertEqual(
                effective_mdr_in(sol, Decimal("1000"), cross_border_currency="UZS"),
                Decimal("11.5"),
            )
            self.assertEqual(
                effective_mdr_in(sol, Decimal("1000"), cross_border_currency="VND"),
                Decimal("9.5"),
            )
            fee = merchant_payin_fee(
                solution=sol,
                amount=Decimal("1000"),
                usd_amount=Decimal("10"),
                cross_border_currency="VND",
            )
            self.assertEqual(fee, Decimal("0.95"))

        tbank = MerchantSolution.objects.get(
            merchant=self.merchant, payment_system__name="TBank", ftd=False
        )
        self.assertEqual(tbank.mdr_in, Decimal("12"))
        self.assertEqual(tbank.min_limit_in, Decimal("1000"))
        self.assertFalse(
            MerchantSolution.objects.filter(
                merchant=self.merchant, payment_system__name="TBank", ftd=True
            ).exists()
        )

    def test_second_apply_keeps_existing_max_limit(self):
        os.environ["APPLY"] = "1"
        run()
        MerchantSolution.objects.filter(
            merchant=self.merchant, payment_system__name="PSB", status=1
        ).update(
            max_limit_in=Decimal("150000"),
            min_limit_in=Decimal("500"),
            max_limit_out=Decimal("90000"),
            mdr_out=Decimal("3"),
        )
        run()
        for sol in MerchantSolution.objects.filter(
            merchant=self.merchant, payment_system__name="PSB", status=1
        ):
            self.assertEqual(sol.min_limit_in, Decimal("100"))
            self.assertEqual(sol.max_limit_in, Decimal("150000"))
            self.assertEqual(sol.max_limit_out, Decimal("90000"))
            self.assertEqual(sol.mdr_in, Decimal("8"))
            self.assertEqual(sol.mdr_out, Decimal("3"))
        self.assertEqual(MerchantGeoMdr.objects.filter(merchant=self.merchant).count(), 2)

    def test_missing_merchant_stops(self):
        os.environ["WHITELIST_USERNAME"] = "no-such-merchant"
        with self.assertRaises(SystemExit):
            run()
