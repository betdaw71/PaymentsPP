import os

from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import TraderTeamRates
from basics.shell_setup_grx import run
from merchant.models import MerchantSolution


class GrxSetupTests(TestCase):
    def test_apply_creates_shops_and_merchants(self):
        os.environ["APPLY"] = "1"
        try:
            run()
        finally:
            os.environ.pop("APPLY", None)

        ozon = TraderTeamRates.objects.get(team__name="GRX Ozon", payment_system__name="OZONRUB")
        qr = TraderTeamRates.objects.get(team__name="GRX KZT QR", payment_system__name="QRKZTIP")
        self.assertEqual(ozon.mdr_in, Decimal("10.5"))
        self.assertIsNone(ozon.xe_markup)
        self.assertEqual(qr.mdr_in, Decimal("9"))
        self.assertEqual(qr.xe_markup, Decimal("1.04"))

        smart = MerchantSolution.objects.get(
            merchant__user__username="smartpay", payment_system__name="OZONRUB", ftd=False, status=1
        )
        platina = MerchantSolution.objects.get(
            merchant__user__username="platinacash", payment_system__name="QRKZTIP", ftd=False, status=1
        )
        self.assertEqual(smart.mdr_in, Decimal("11"))
        self.assertIsNone(smart.xe_markup)
        self.assertEqual(platina.mdr_in, Decimal("10"))
        self.assertEqual(platina.xe_markup, Decimal("1.05"))
        self.assertTrue(User.objects.filter(username="grx_ozon").exists())
        self.assertTrue(User.objects.filter(username="grx_kzt_qr").exists())
