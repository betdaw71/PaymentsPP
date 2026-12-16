import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.shell_setup_guten import GEO, MDR, MERCHANT_USERNAME, PS_NAME, run
from merchant.models import MerchantSolution
from payments.pipay_client import pipay_method_for


class GutenSetupTests(TestCase):
    def test_tbank_uzs_is_pipay_m2tbank(self):
        self.assertEqual(pipay_method_for(PS_NAME, GEO), ("m2tbank", "tbank"))
        self.assertEqual(MDR, Decimal("9.3"))
        self.assertEqual(MERCHANT_USERNAME, "guten")

    def test_apply_creates_guten_on_tbank(self):
        os.environ["APPLY"] = "1"
        try:
            out = run()
        finally:
            os.environ.pop("APPLY", None)

        self.assertTrue(User.objects.filter(username="guten").exists())
        sol = MerchantSolution.objects.get(
            merchant__user__username="guten",
            payment_system__name="TBank",
            ftd=False,
            status=1,
        )
        self.assertEqual(sol.mdr_in, Decimal("9.3"))
        self.assertEqual(sol.mdr_out, Decimal("9.3"))
        self.assertEqual(sol.min_limit_in, Decimal("100"))
        self.assertEqual(sol.max_limit_in, Decimal("150000"))
        self.assertEqual(sol.payment_system.currency.symbol, "RUB")
        self.assertTrue(out["token"])
        self.assertTrue(out["private_key"])
        self.assertEqual(out["password"], "Guten_2026!")
        self.assertEqual(out["mdr"], "9.3")

        os.environ["APPLY"] = "1"
        try:
            again = run()
        finally:
            os.environ.pop("APPLY", None)
        self.assertEqual(again["token"], out["token"])
        self.assertEqual(again["private_key"], out["private_key"])
        self.assertEqual(again["password"], "Guten_2026!")
