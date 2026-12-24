import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Currency, Language, PaymentSystem, TrafficType
from basics.shell_setup_payadmit import run
from merchant.models import Merchant, MerchantSolution
from payments.models import APIKeys
from rest_framework.authtoken.models import Token


class PayadmitSetupTest(TestCase):
    def setUp(self):
        Language.objects.create(name="English")
        self.kzt = Currency.objects.create(name="Tenge", symbol="KZT")
        self.kgs = Currency.objects.create(name="Som", symbol="KGS")
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        TrafficType.objects.create(name="Standard")
        PaymentSystem.objects.create(
            name="C2C",
            currency=self.rub,
            required_fields={"card_number": {}},
            usdt_exchange_rate=Decimal("90"),
            in_on=True,
        )
        for name in ("C2C", "PHONEKZT", "C2CKZT"):
            PaymentSystem.objects.create(
                name=name,
                currency=self.kzt,
                required_fields={"card_number": {}},
                usdt_exchange_rate=Decimal("500"),
                in_on=True,
            )
        for name in ("QRKGS", "C2CKGS", "PHONEKGS"):
            PaymentSystem.objects.create(
                name=name,
                currency=self.kgs,
                required_fields={"phone": {}},
                usdt_exchange_rate=Decimal("87"),
                in_on=True,
            )

    def tearDown(self):
        os.environ.pop("APPLY", None)
        os.environ.pop("PAYADMIT_PASSWORD", None)

    def test_dry_run_creates_nothing(self):
        os.environ.pop("APPLY", None)
        result = run(password="PayadmitPass1")
        self.assertEqual(result, {})
        self.assertFalse(User.objects.filter(username="payadmit").exists())
        self.assertFalse(Merchant.objects.filter(user__username="payadmit").exists())

    def test_apply_creates_kzt_and_kgs_methods(self):
        os.environ["APPLY"] = "1"
        result = run(password="PayadmitPass1")
        user = User.objects.get(username="payadmit")
        self.assertTrue(user.check_password("PayadmitPass1"))
        merchant = user.merchant
        self.assertEqual(result["mdr"], "8.5")
        self.assertEqual(result["password"], "PayadmitPass1")
        self.assertTrue(APIKeys.objects.filter(merchant=merchant, active=True).exists())
        self.assertTrue(Token.objects.filter(user=user).exists())
        linked = {
            (ps.name, ps.currency.symbol)
            for ps in merchant.payment_systems.select_related("currency")
        }
        self.assertEqual(
            linked,
            {
                ("C2C", "KZT"),
                ("PHONEKZT", "KZT"),
                ("C2CKZT", "KZT"),
                ("QRKGS", "KGS"),
                ("C2CKGS", "KGS"),
                ("PHONEKGS", "KGS"),
            },
        )
        self.assertNotIn(("C2C", "RUB"), linked)
        solutions = MerchantSolution.objects.filter(merchant=merchant, status=1).select_related(
            "payment_system", "payment_system__currency"
        )
        self.assertEqual(solutions.count(), 12)
        expected = {
            ("C2C", "KZT"): (Decimal("1000"), Decimal("1000000")),
            ("PHONEKZT", "KZT"): (Decimal("1000"), Decimal("1000000")),
            ("C2CKZT", "KZT"): (Decimal("4000"), Decimal("500000")),
            ("QRKGS", "KGS"): (Decimal("100"), Decimal("500000")),
            ("C2CKGS", "KGS"): (Decimal("100"), Decimal("500000")),
            ("PHONEKGS", "KGS"): (Decimal("100"), Decimal("500000")),
        }
        for sol in solutions:
            key = (sol.payment_system.name, sol.payment_system.currency.symbol)
            self.assertEqual(sol.mdr_in, Decimal("8.5"))
            self.assertEqual(sol.mdr_out, Decimal("8.5"))
            self.assertEqual((sol.min_limit_in, sol.max_limit_in), expected[key])
            self.assertEqual(sol.min_limit_out, Decimal("0"))
            self.assertEqual(sol.max_limit_out, Decimal("0"))
            self.assertIn(sol.ftd, (False, True))

    def test_second_apply_keeps_password_and_token(self):
        os.environ["APPLY"] = "1"
        first = run(password="PayadmitPass1")
        second = run(password="OtherPass99")
        user = User.objects.get(username="payadmit")
        self.assertTrue(user.check_password("PayadmitPass1"))
        self.assertFalse(user.check_password("OtherPass99"))
        self.assertEqual(second["password"], "")
        self.assertEqual(second["token"], first["token"])
        self.assertEqual(second["private_key"], first["private_key"])
        self.assertEqual(Merchant.objects.filter(user__username="payadmit").count(), 1)
        solutions = MerchantSolution.objects.filter(merchant__user__username="payadmit", status=1)
        self.assertEqual(solutions.count(), 12)
        solutions.update(mdr_in=Decimal("1"), min_limit_in=Decimal("50"), max_limit_in=Decimal("9000"))
        run(password="OtherPass99")
        restored = {
            (sol.payment_system.name, sol.payment_system.currency.symbol): sol
            for sol in MerchantSolution.objects.filter(
                merchant__user__username="payadmit", status=1
            ).select_related("payment_system", "payment_system__currency")
        }
        self.assertEqual(restored[("C2C", "KZT")].min_limit_in, Decimal("1000"))
        self.assertEqual(restored[("C2CKZT", "KZT")].min_limit_in, Decimal("4000"))
        self.assertEqual(restored[("QRKGS", "KGS")].max_limit_in, Decimal("500000"))
        for sol in restored.values():
            self.assertEqual(sol.mdr_in, Decimal("8.5"))
