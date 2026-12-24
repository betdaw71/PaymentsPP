import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Currency, Language, PaymentSystem, TrafficType
from basics.shell_setup_bitwire import run
from merchant.models import Merchant, MerchantSolution
from payments.integrations.bitwire.models import BitwireIntegrationConfig


class BitwireSetupTest(TestCase):
    def setUp(self):
        Language.objects.create(name="English")
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        TrafficType.objects.create(name="Standard")
        for name in ("C2C", "SBP"):
            PaymentSystem.objects.create(
                name=name,
                currency=self.rub,
                required_fields={"card_number": {}} if name == "C2C" else {"phone": {}},
                usdt_exchange_rate=Decimal("90"),
                in_on=True,
                out_on=True,
            )

    def tearDown(self):
        os.environ.pop("APPLY", None)
        os.environ.pop("BITWIRE_PASSWORD", None)
        os.environ.pop("BITWIRE_PAYOUT", None)

    def test_dry_run_creates_nothing(self):
        os.environ.pop("APPLY", None)
        result = run(password="BitwirePass1")
        self.assertEqual(result, {})
        self.assertFalse(User.objects.filter(username="bitwire").exists())
        self.assertFalse(Merchant.objects.filter(user__username="bitwire").exists())

    def test_apply_creates_shop_keys_and_rub_methods(self):
        os.environ["APPLY"] = "1"
        result = run(password="BitwirePass1")
        user = User.objects.get(username="bitwire")
        self.assertTrue(user.check_password("BitwirePass1"))
        self.assertEqual(user.email, "bitwire@merchant.local")
        self.assertEqual(result["mdr"], "8.5")
        self.assertEqual(result["password"], "BitwirePass1")
        config = BitwireIntegrationConfig.objects.get(merchant=user.merchant)
        self.assertEqual(result["api_key"], config.api_key)
        self.assertEqual(result["secret_key"], config.secret_key)
        linked = {(ps.name, ps.currency.symbol) for ps in user.merchant.payment_systems.select_related("currency")}
        self.assertEqual(linked, {("C2C", "RUB"), ("SBP", "RUB")})
        solution = MerchantSolution.objects.get(merchant=user.merchant, payment_system__name="SBP", ftd=False)
        self.assertEqual(solution.mdr_in, Decimal("8.5"))
        self.assertEqual(solution.min_limit_in, Decimal("1000"))
        self.assertEqual(solution.max_limit_out, Decimal("150000"))

        again = run(password="OtherPass1")
        self.assertEqual(again["password"], "")
        self.assertEqual(again["api_key"], config.api_key)
        self.assertTrue(User.objects.get(username="bitwire").check_password("BitwirePass1"))
