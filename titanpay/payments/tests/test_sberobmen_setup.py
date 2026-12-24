import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import (
    Balance,
    Currency,
    Language,
    PaymentDetailsGroup,
    PaymentSystem,
    Trader,
    TraderTeam,
)
from basics.shell_setup_sberobmen import BANK_MDR, BANK_PS_NAMES, GEO, MDR, MERCHANT_USERNAME, PS_NAME, run
from merchant.models import Merchant, MerchantGeoMdr, MerchantSolution
from payments.pipay_client import pipay_method_for


class SberObmenSetupTests(TestCase):
    def test_ozon_geos_match_pipay_catalog(self):
        self.assertEqual(pipay_method_for("Ozon", "TJS"), ("m2ontjs", "ozon"))
        self.assertEqual(pipay_method_for("Ozon", "UZS"), ("m2onuzs", "ozon"))
        self.assertEqual(pipay_method_for(PS_NAME, GEO), ("ozonsbp", "ozon"))
        self.assertEqual(MDR, Decimal("10"))
        self.assertEqual(BANK_MDR, Decimal("7.5"))
        self.assertEqual(BANK_PS_NAMES, ("PSB", "Uralsib", "Gazprombank"))
        self.assertEqual(MERCHANT_USERNAME, "SberObmen")

    def test_apply_creates_sberobmen_on_ozon_vietnam(self):
        rub, _ = Currency.objects.get_or_create(symbol="RUB", defaults={"name": "Russian Ruble"})
        for name in BANK_PS_NAMES:
            PaymentSystem.objects.get_or_create(
                name=name,
                currency=rub,
                defaults={
                    "usdt_exchange_rate": Decimal("100"),
                    "in_on": True,
                    "required_fields": {},
                },
            )
        os.environ["APPLY"] = "1"
        try:
            out = run()
        finally:
            os.environ.pop("APPLY", None)

        self.assertTrue(User.objects.filter(username="SberObmen").exists())
        sol = MerchantSolution.objects.get(
            merchant__user__username="SberObmen",
            payment_system__name="Ozon",
            ftd=False,
            status=1,
        )
        self.assertEqual(sol.mdr_in, Decimal("10"))
        self.assertEqual(sol.mdr_out, Decimal("10"))
        self.assertEqual(sol.min_limit_in, Decimal("100"))
        self.assertEqual(sol.max_limit_in, Decimal("150000"))
        self.assertEqual(sol.payment_system.currency.symbol, "RUB")
        self.assertTrue(out["token"])
        self.assertTrue(out["private_key"])
        self.assertEqual(out["password"], "SberObmen_2026!")
        self.assertEqual(out["mdr"], "10")
        self.assertEqual(out["bank_mdr"], "7.5")
        merchant = Merchant.objects.get(user__username="SberObmen")
        self.assertTrue(merchant.deferred_invoice)
        geo = MerchantGeoMdr.objects.get(
            merchant=merchant,
            payment_system__name="Ozon",
            cross_border_currency="VND",
        )
        self.assertEqual(geo.mdr_in, Decimal("10"))
        for name in BANK_PS_NAMES:
            bank = MerchantSolution.objects.get(
                merchant=merchant,
                payment_system__name=name,
                ftd=False,
                status=1,
            )
            self.assertEqual(bank.mdr_in, Decimal("7.5"))
            self.assertEqual(bank.min_limit_in, Decimal("100"))

        os.environ["APPLY"] = "1"
        try:
            again = run()
        finally:
            os.environ.pop("APPLY", None)
        self.assertEqual(again["token"], out["token"])
        self.assertEqual(again["private_key"], out["private_key"])
        self.assertEqual(again["password"], "")

    def test_apply_opens_pipay_ozon_group_for_vietnam(self):
        rub, _ = Currency.objects.get_or_create(symbol="RUB", defaults={"name": "Russian Ruble"})
        language, _ = Language.objects.get_or_create(name="English")
        for name in BANK_PS_NAMES:
            PaymentSystem.objects.get_or_create(
                name=name,
                currency=rub,
                defaults={
                    "usdt_exchange_rate": Decimal("100"),
                    "in_on": True,
                    "required_fields": {},
                },
            )
        team = TraderTeam.objects.create(name="PiPay", rate_in=Decimal("11.2"))
        trader_user = User.objects.create_user("pipay", "x")
        trader = Trader.objects.create(
            user=trader_user,
            team=team,
            language=language,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("50000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            blocked=False,
        )
        os.environ["APPLY"] = "1"
        try:
            run()
        finally:
            os.environ.pop("APPLY", None)
        group = PaymentDetailsGroup.objects.get(trader=trader, payment_system__name="Ozon")
        self.assertEqual(group.status, 1)
        self.assertTrue(group.in_active)
        self.assertTrue(group.allowed_traffic.filter(name="Standard").exists())
        trader.refresh_from_db()
        self.assertTrue(trader.manual_mode)
