import os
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
    TrafficType,
)
from basics.shell_setup_mnotka_ozon import run
from merchant.models import Merchant, MerchantSolution
from payments.models import RoutingCascade, RoutingCascadeSlot
from trade.utils import choose_trader_in


class MnotkaOzonSetupTest(TestCase):
    def setUp(self):
        self.language = Language.objects.create(name="English")
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        self.traffic = TrafficType.objects.create(name="Standard")
        self.ozon = PaymentSystem.objects.create(
            name="Ozon",
            currency=self.rub,
            required_fields={"phone": {}, "card_number": {}},
            usdt_exchange_rate=Decimal("90"),
            in_on=True,
        )
        self.psb = PaymentSystem.objects.create(
            name="PSB",
            currency=self.rub,
            required_fields={"phone": {}, "card_number": {}},
            usdt_exchange_rate=Decimal("90"),
            in_on=True,
        )
        self.team = TraderTeam.objects.create(name="mnotka", rate_in=Decimal("9.5"), rate_out=Decimal("9.5"))
        TraderTeamRates.objects.create(
            team=self.team,
            payment_system=self.psb,
            mdr_in=Decimal("9.5"),
            mdr_out=Decimal("9.5"),
        )
        user = User.objects.create_user(username="mnotka", password="KeepPass1")
        self.trader = Trader.objects.create(
            user=user,
            language=self.language,
            team=self.team,
            currency=self.rub,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("100000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            is_boss=True,
            manual_mode=True,
        )
        self.pipay_team = TraderTeam.objects.create(name="PiPay")
        pipay_user = User.objects.create_user(username="pipay", password="x")
        self.pipay = Trader.objects.create(
            user=pipay_user,
            language=self.language,
            team=self.pipay_team,
            currency=self.rub,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("100000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        cascade = RoutingCascade.objects.create(payment_system=self.ozon, merchant=None)
        RoutingCascadeSlot.objects.create(cascade=cascade, trader=self.pipay, position=0)

    def tearDown(self):
        os.environ.pop("APPLY", None)
        os.environ.pop("MNOTKA_OZON_GEO", None)
        os.environ.pop("MNOTKA_OZON_BANK", None)

    def test_dry_run_changes_nothing(self):
        os.environ.pop("APPLY", None)
        self.assertEqual(run(), {})
        self.assertFalse(TraderTeamRates.objects.filter(team=self.team, payment_system=self.ozon).exists())
        self.assertFalse(PaymentDetailsGroup.objects.filter(trader=self.trader, payment_system=self.ozon).exists())
        cascade = RoutingCascade.objects.get(payment_system=self.ozon, merchant=None)
        self.assertEqual(list(cascade.slots.values_list("trader__user__username", flat=True)), ["pipay"])

    def test_apply_binds_ozon_without_changing_psb(self):
        os.environ["APPLY"] = "1"
        result = run()
        self.assertEqual(result["mdr"], "9")
        self.assertEqual(result["geo"], "TJS")
        rate = TraderTeamRates.objects.get(team=self.team, payment_system=self.ozon)
        self.assertEqual(rate.mdr_in, Decimal("9"))
        self.assertEqual(rate.mdr_out, Decimal("9"))
        psb = TraderTeamRates.objects.get(team=self.team, payment_system=self.psb)
        self.assertEqual(psb.mdr_in, Decimal("9.5"))
        self.team.refresh_from_db()
        self.assertEqual(self.team.rate_in, Decimal("9.5"))
        group = PaymentDetailsGroup.objects.get(trader=self.trader, payment_system=self.ozon, owner="mnotka Ozon")
        self.assertTrue(group.transgran)
        self.assertEqual(group.transgran_geo, "TJS")
        self.assertEqual(group.bank_name, "Vasl Bank")
        self.assertEqual(group.status, 1)
        self.assertFalse(PaymentDetails.objects.filter(group=group).exists())
        cascade = RoutingCascade.objects.get(payment_system=self.ozon, merchant=None)
        names = list(
            cascade.slots.order_by("position").values_list("trader__user__username", flat=True)
        )
        self.assertEqual(names, ["pipay", "mnotka"])
        self.assertTrue(User.objects.get(username="mnotka").check_password("KeepPass1"))

    def test_live_tjs_requisite_takes_ozon_order(self):
        os.environ["APPLY"] = "1"
        run()
        merchant_user = User.objects.create_user(username="emirates", password="x")
        merchant = Merchant.objects.create(
            user=merchant_user,
            language=self.language,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        merchant.payment_systems.add(self.ozon)
        MerchantSolution.objects.create(
            merchant=merchant,
            payment_system=self.ozon,
            traffic=self.traffic,
            status=1,
            mdr_in=Decimal("10.5"),
            mdr_out=Decimal("10.5"),
            min_limit_in=Decimal("100"),
            max_limit_in=Decimal("150000"),
        )
        group = PaymentDetailsGroup.objects.get(trader=self.trader, owner="mnotka Ozon")
        detail = PaymentDetails.objects.create(
            group=group,
            status=1,
            amount=Decimal("999999999"),
            phone="+992901110099",
            deposit_number="10000000000000000099",
            bank_name="Vasl Bank",
            transgran=True,
            transgran_geo="TJS",
        )
        picked, _usd, _ps, ok = choose_trader_in(
            Decimal("1500"),
            self.ozon,
            self.traffic,
            [],
            0,
            merchant=merchant,
            cross_border_currency="",
        )
        self.assertTrue(ok)
        self.assertEqual(picked.id, detail.id)
        uzs, _usd, _ps, uzs_ok = choose_trader_in(
            Decimal("1500"),
            self.ozon,
            self.traffic,
            [],
            0,
            merchant=merchant,
            cross_border_currency="UZS",
        )
        self.assertFalse(uzs_ok)
        self.assertIsNone(uzs)
