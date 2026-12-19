import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.shell_setup_sberobmen import GEO, MDR, MERCHANT_USERNAME, PS_NAME, run
from merchant.models import Merchant, MerchantSolution
from payments.pipay_client import pipay_method_for


class SberObmenSetupTests(TestCase):
    def test_ozon_geos_match_pipay_catalog(self):
        self.assertEqual(pipay_method_for("Ozon", "TJS"), ("m2ontjs", "ozon"))
        self.assertEqual(pipay_method_for("Ozon", "UZS"), ("m2onuzs", "ozon"))
        self.assertEqual(pipay_method_for(PS_NAME, GEO), ("ozonsbp", "ozon"))
        self.assertEqual(MDR, Decimal("10"))
        self.assertEqual(MERCHANT_USERNAME, "SberObmen")

    def test_apply_creates_sberobmen_on_ozon_vietnam(self):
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
        merchant = Merchant.objects.get(user__username="SberObmen")
        self.assertTrue(merchant.deferred_invoice)

        os.environ["APPLY"] = "1"
        try:
            again = run()
        finally:
            os.environ.pop("APPLY", None)
        self.assertEqual(again["token"], out["token"])
        self.assertEqual(again["private_key"], out["private_key"])
        self.assertEqual(again["password"], "SberObmen_2026!")
