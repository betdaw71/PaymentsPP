import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.authtoken.models import Token

from basics.models import Currency, PaymentSystem
from basics.shell_add_sberobmen_banks import BANK_PS_NAMES, run
from basics.shell_setup_sberobmen import run as setup_sberobmen
from merchant.models import MerchantSolution
from payments.models import APIKeys


class SberObmenBankScriptTests(TestCase):
    def setUp(self):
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
            setup_sberobmen()
        finally:
            os.environ.pop("APPLY", None)
        MerchantSolution.objects.filter(
            merchant__user__username="SberObmen",
            payment_system__name__in=BANK_PS_NAMES,
        ).delete()

    def test_adds_banks_and_keeps_credentials(self):
        user = User.objects.get(username="SberObmen")
        password = user.password
        token = Token.objects.get(user=user).key
        private_key = str(APIKeys.objects.get(merchant__user=user, active=True).private_key)

        os.environ["APPLY"] = "1"
        try:
            run()
        finally:
            os.environ.pop("APPLY", None)

        user.refresh_from_db()
        self.assertEqual(user.password, password)
        self.assertEqual(Token.objects.get(user=user).key, token)
        self.assertEqual(Token.objects.filter(user=user).count(), 1)
        self.assertEqual(
            str(APIKeys.objects.get(merchant__user=user, active=True).private_key),
            private_key,
        )
        ozon = MerchantSolution.objects.get(
            merchant__user=user,
            payment_system__name="Ozon",
            ftd=False,
            status=1,
        )
        self.assertEqual(ozon.mdr_in, Decimal("10"))
        for name in BANK_PS_NAMES:
            sol = MerchantSolution.objects.get(
                merchant__user=user,
                payment_system__name=name,
                ftd=False,
                status=1,
            )
            self.assertEqual(sol.mdr_in, Decimal("7.5"))
            self.assertEqual(sol.min_limit_in, Decimal("100"))
