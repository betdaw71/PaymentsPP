from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from basics.models import Currency, PaymentSystem, Trader, TraderTeam, TraderTeamRates
from trade.utils import payin_team_rate


@override_settings(PSB_BANK_PS_NAMES="Vasl Bank,Dushanbe City Bank")
class PsbBankRateTest(TestCase):
    def setUp(self):
        rub = Currency.objects.create(name="Ruble", symbol="RUB")
        fields = {"required_fields": {}, "currency": rub}
        self.psb = PaymentSystem.objects.create(name="PSB", **fields)
        self.vasl = PaymentSystem.objects.create(name="Vasl Bank", **fields)
        self.dushanbe = PaymentSystem.objects.create(name="Dushanbe City Bank", **fields)
        self.team = TraderTeam.objects.create(name="clownpay", rate_in=Decimal("5.5"), rate_out=Decimal("5.5"))
        user = User.objects.create_user(username="clownpay", password="x")
        Trader.objects.create(user=user, team=self.team, currency=rub)
        TraderTeamRates.objects.create(team=self.team, payment_system=self.psb, mdr_in=Decimal("5.5"), mdr_out=Decimal("5.5"))
        TraderTeamRates.objects.create(team=self.team, payment_system=self.vasl, mdr_in=Decimal("5.5"), mdr_out=Decimal("5.5"))
        TraderTeamRates.objects.create(
            team=self.team, payment_system=self.dushanbe, mdr_in=Decimal("9"), mdr_out=Decimal("9")
        )

    def test_dushanbe_group_uses_bank_rate(self):
        rate = payin_team_rate(self.team, self.psb, self.dushanbe)
        self.assertEqual(rate.mdr_in, Decimal("9"))

    def test_vasl_group_uses_bank_rate(self):
        rate = payin_team_rate(self.team, self.psb, self.vasl)
        self.assertEqual(rate.mdr_in, Decimal("5.5"))

    def test_missing_bank_rate_falls_back_to_order_method(self):
        TraderTeamRates.objects.filter(team=self.team, payment_system=self.dushanbe).delete()
        rate = payin_team_rate(self.team, self.psb, self.dushanbe)
        self.assertEqual(rate.payment_system_id, self.psb.id)
        self.assertEqual(rate.mdr_in, Decimal("5.5"))
