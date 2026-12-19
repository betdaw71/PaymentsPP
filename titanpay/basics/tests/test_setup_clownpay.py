import os

os.environ["CLOWNPAY_IMPORT"] = "1"

from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import (
    Balance,
    Currency,
    Language,
    PaymentDetails,
    PaymentDetailsGroup,
    PaymentSystem,
    Trader,
    TraderTeam,
    TraderTeamRates,
)
from basics.shell_setup_clownpay import run
from payments.models import RoutingCascade, RoutingCascadeSlot
from trade.utils import payin_team_rate


class ClownpaySetupTest(TestCase):
    def setUp(self):
        self.language = Language.objects.create(name="English")
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        fields = {"required_fields": {}, "currency": self.rub, "sbp_compatible": False}
        self.psb = PaymentSystem.objects.create(name="PSB", **fields)
        self.vasl = PaymentSystem.objects.create(name="Vasl Bank", **fields)
        self.dushanbe = PaymentSystem.objects.create(name="Dushanbe City Bank", **fields)
        team = TraderTeam.objects.create(name="mnotka", rate_in=Decimal("9.5"), rate_out=Decimal("9.5"))
        user = User.objects.create_user(username="mnotka", password="x")
        balance = Balance.objects.create(type=0, amount=Decimal("10"))
        frozen = Balance.objects.create(type=1, amount=Decimal("0"))
        self.mnotka = Trader.objects.create(
            user=user,
            team=team,
            language=self.language,
            currency=self.rub,
            balance_usdt=balance,
            frozen_balance_usdt=frozen,
            is_boss=True,
        )
        cascade = RoutingCascade.objects.create(payment_system=self.psb, merchant=None)
        RoutingCascadeSlot.objects.create(cascade=cascade, trader=self.mnotka, position=0)

    def _apply(self):
        os.environ["APPLY"] = "1"
        try:
            run()
        finally:
            os.environ["APPLY"] = "0"

    def test_creates_trader_rates_and_keeps_mnotka_cascade(self):
        self._apply()
        trader = Trader.objects.select_related("team", "user").get(user__username="clownpay")
        self.assertTrue(trader.manual_mode)
        self.assertFalse(trader.blocked)
        rates = {
            row.payment_system.name: row.mdr_in
            for row in TraderTeamRates.objects.filter(team=trader.team).select_related("payment_system")
        }
        self.assertEqual(rates["Vasl Bank"], Decimal("5.50"))
        self.assertEqual(rates["Dushanbe City Bank"], Decimal("9.00"))
        self.assertEqual(rates["PSB"], Decimal("5.50"))
        self.assertEqual(rates["Gazprombank"], Decimal("5.50"))
        self.assertEqual(rates["Uralsib"], Decimal("5.50"))
        groups = set(
            PaymentDetailsGroup.objects.filter(trader=trader).values_list("payment_system__name", flat=True)
        )
        self.assertEqual(groups, {"Vasl Bank", "Dushanbe City Bank"})
        self.assertFalse(PaymentDetails.objects.filter(group__trader=trader).exists())
        slots = list(
            RoutingCascadeSlot.objects.filter(cascade__payment_system=self.psb, cascade__merchant__isnull=True)
            .order_by("position")
            .values_list("trader__user__username", flat=True)
        )
        self.assertEqual(slots, ["mnotka", "clownpay"])
        self.assertEqual(
            payin_team_rate(trader.team, self.psb, self.dushanbe).mdr_in,
            Decimal("9.00"),
        )
        self.assertEqual(
            payin_team_rate(trader.team, self.psb, self.vasl).mdr_in,
            Decimal("5.50"),
        )

    def test_second_apply_does_not_duplicate_cascade_slot(self):
        self._apply()
        self._apply()
        self.assertEqual(Trader.objects.filter(user__username="clownpay").count(), 1)
        self.assertEqual(
            RoutingCascadeSlot.objects.filter(
                cascade__payment_system=self.psb,
                trader__user__username="clownpay",
            ).count(),
            1,
        )
        self.assertEqual(PaymentDetailsGroup.objects.filter(trader__user__username="clownpay").count(), 2)
