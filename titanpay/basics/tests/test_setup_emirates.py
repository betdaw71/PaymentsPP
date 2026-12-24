import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Currency, Language, PaymentSystem, TrafficType
from basics.shell_setup_emirates import run
from merchant.models import Merchant, MerchantSolution
from payments.models import APIKeys
from rest_framework.authtoken.models import Token


class EmiratesSetupTest(TestCase):
    def setUp(self):
        Language.objects.create(name="English")
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        TrafficType.objects.create(name="Standard")
        for name in ("PSB", "Uralsib", "Gazprombank"):
            PaymentSystem.objects.create(
                name=name,
                currency=self.rub,
                required_fields={"phone": {}, "card_number": {}},
                usdt_exchange_rate=Decimal("90"),
                in_on=True,
            )

    def tearDown(self):
        os.environ.pop("APPLY", None)
        os.environ.pop("EMIRATES_PASSWORD", None)

    def test_dry_run_creates_nothing(self):
        os.environ.pop("APPLY", None)
        result = run(password="EmiratesPass1")
        self.assertEqual(result, {})
        self.assertFalse(User.objects.filter(username="emirates").exists())
        self.assertFalse(Merchant.objects.filter(user__username="emirates").exists())

    def test_dry_run_user_without_merchant(self):
        User.objects.create_user(username="emirates", password="EmiratesPass1")
        os.environ.pop("APPLY", None)
        result = run(password="EmiratesPass1")
        self.assertEqual(result, {})
        self.assertFalse(Merchant.objects.filter(user__username="emirates").exists())

    def test_apply_creates_merchant_at_7_5(self):
        os.environ["APPLY"] = "1"
        result = run(password="EmiratesPass1")
        user = User.objects.get(username="emirates")
        self.assertTrue(user.check_password("EmiratesPass1"))
        merchant = user.merchant
        self.assertEqual(result["mdr"], "7.5")
        self.assertEqual(result["password"], "EmiratesPass1")
        self.assertTrue(APIKeys.objects.filter(merchant=merchant, active=True).exists())
        self.assertTrue(Token.objects.filter(user=user).exists())
        self.assertEqual(
            set(merchant.payment_systems.values_list("name", flat=True)),
            {"PSB", "Uralsib", "Gazprombank"},
        )
        solutions = MerchantSolution.objects.filter(merchant=merchant, status=1)
        self.assertEqual(solutions.count(), 6)
        for sol in solutions:
            self.assertEqual(sol.mdr_in, Decimal("7.5"))
            self.assertEqual(sol.mdr_out, Decimal("7.5"))
            self.assertEqual(sol.min_limit_in, Decimal("100"))
            self.assertEqual(sol.max_limit_in, Decimal("500000"))

    def test_second_apply_keeps_password_and_token(self):
        os.environ["APPLY"] = "1"
        first = run(password="EmiratesPass1")
        second = run(password="OtherPass99")
        user = User.objects.get(username="emirates")
        self.assertTrue(user.check_password("EmiratesPass1"))
        self.assertFalse(user.check_password("OtherPass99"))
        self.assertEqual(second["password"], "")
        self.assertEqual(second["token"], first["token"])
        self.assertEqual(second["private_key"], first["private_key"])
        self.assertEqual(Merchant.objects.filter(user__username="emirates").count(), 1)
        solutions = MerchantSolution.objects.filter(merchant__user__username="emirates", status=1)
        self.assertEqual(solutions.count(), 6)
        solutions.update(min_limit_in=Decimal("1000"))
        run(password="OtherPass99")
        for sol in MerchantSolution.objects.filter(merchant__user__username="emirates", status=1):
            self.assertEqual(sol.min_limit_in, Decimal("100"))
            self.assertEqual(sol.max_limit_in, Decimal("500000"))
