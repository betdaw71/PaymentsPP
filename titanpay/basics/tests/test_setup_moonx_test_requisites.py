import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from basics.models import (
    Balance,
    Currency,
    Language,
    PaymentDetails,
    PaymentSystem,
    Trader,
    TraderTeam,
    TraderTeamRates,
    TrafficType,
)
from basics.shell_disable_moonx_test_requisites import run as disable_run
from basics.shell_setup_moonx_test_requisites import SLOTS, run
from merchant.models import Merchant, MerchantSolution
from payments.models import RoutingCascade, RoutingCascadeSlot
from trade.utils import choose_trader_in


@override_settings(MOONX_TEST_TRADER_USERNAME="moonx_test")
class MoonxTestRequisitesSetupTest(TestCase):
    def setUp(self):
        self.language = Language.objects.create(name="English")
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        self.traffic = TrafficType.objects.create(name="Standard")
        self.systems = {}
        for name in ("PSB", "Uralsib", "Gazprombank"):
            self.systems[name] = PaymentSystem.objects.create(
                name=name,
                currency=self.rub,
                required_fields={"phone": {}, "card_number": {}},
                usdt_exchange_rate=Decimal("90"),
                in_on=True,
            )
        self.moonx = self._merchant("moonx", Decimal("6.5"))
        self.other = self._merchant("otherbank", Decimal("6.5"))
        self.live = self._live_trader()

    def tearDown(self):
        os.environ.pop("APPLY", None)

    def _merchant(self, username, mdr):
        user = User.objects.create_user(username=username, password="x")
        merchant = Merchant.objects.create(
            user=user,
            language=self.language,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        for ps in self.systems.values():
            merchant.payment_systems.add(ps)
            MerchantSolution.objects.create(
                merchant=merchant,
                payment_system=ps,
                traffic=self.traffic,
                mdr_in=mdr,
                mdr_out=mdr,
                min_limit_in=Decimal("100000"),
                max_limit_in=Decimal("150000"),
            )
        return merchant

    def _live_trader(self):
        team = TraderTeam.objects.create(name="live-psb")
        for ps in self.systems.values():
            TraderTeamRates.objects.create(team=team, payment_system=ps, mdr_in=Decimal("5"), mdr_out=Decimal("5"))
        user = User.objects.create_user(username="livepsb", password="x")
        trader = Trader.objects.create(
            user=user,
            team=team,
            language=self.language,
            currency=self.rub,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("100000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            is_boss=True,
            manual_mode=True,
        )
        from basics.models import PaymentDetailsGroup

        deposits = {
            "PSB": "99200000000000000901",
            "Uralsib": "99200000000000000902",
            "Gazprombank": "99200000000000000903",
        }
        for ps in self.systems.values():
            group = PaymentDetailsGroup.objects.create(
                trader=trader,
                currency=self.rub,
                payment_system=ps,
                status=1,
                in_active=True,
                work_type="by_card",
                owner=f"Live {ps.name}",
                transgran=True,
                transgran_geo="TJS",
                bank_name="Vasl Bank",
                min_amount_in=Decimal("0"),
                max_amount_in=Decimal("150000"),
            )
            group.allowed_traffic.add(self.traffic)
            PaymentDetails.objects.create(
                group=group,
                status=1,
                phone="+992900009999",
                card_number="2200000000000999",
                deposit_number=deposits[ps.name],
                bank_name="Vasl Bank",
                transgran=True,
                transgran_geo="TJS",
            )
            cascade = RoutingCascade.objects.create(payment_system=ps, merchant=None)
            RoutingCascadeSlot.objects.create(cascade=cascade, trader=trader, position=0)
        return trader

    def _pick(self, merchant, ps_name):
        detail, _usd, _ps, ok = choose_trader_in(
            Decimal("100000"),
            self.systems[ps_name],
            self.traffic,
            [],
            0,
            merchant=merchant,
        )
        return detail if ok else None

    def test_dry_run_does_not_create_trader(self):
        os.environ.pop("APPLY", None)
        run()
        self.assertFalse(Trader.objects.filter(user__username="moonx_test").exists())

    def test_apply_gives_moonx_test_requisites_and_keeps_other_merchant_live(self):
        os.environ["APPLY"] = "1"
        run()
        trader = Trader.objects.get(user__username="moonx_test")
        self.assertEqual(
            PaymentDetails.objects.filter(group__trader=trader, status=1).count(),
            9,
        )
        solution = MerchantSolution.objects.get(merchant=self.moonx, payment_system=self.systems["PSB"], ftd=False)
        self.assertEqual(solution.mdr_in, Decimal("6.5"))
        self.assertEqual(solution.min_limit_in, Decimal("100000"))

        for ps_name in self.systems:
            picked = self._pick(self.moonx, ps_name)
            self.assertIsNotNone(picked, ps_name)
            self.assertEqual(picked.group.trader_id, trader.id)
            self.assertIn(picked.phone, {slot["phone"] for slot in SLOTS[ps_name]})
            self.assertEqual(picked.transgran_geo, "TJS")

            other = self._pick(self.other, ps_name)
            self.assertIsNotNone(other, ps_name)
            self.assertEqual(other.group.trader_id, self.live.id)
            self.assertEqual(other.phone, "+992900009999")

        default_slots = RoutingCascadeSlot.objects.filter(cascade__merchant__isnull=True, cascade__payment_system=self.systems["PSB"])
        self.assertEqual(list(default_slots.values_list("trader_id", flat=True)), [self.live.id])

    def test_disable_returns_moonx_to_live_cascade(self):
        os.environ["APPLY"] = "1"
        run()
        os.environ.pop("APPLY", None)
        disable_run()
        self.assertTrue(
            RoutingCascade.objects.filter(merchant=self.moonx, payment_system=self.systems["PSB"]).exists()
        )
        picked = self._pick(self.moonx, "PSB")
        self.assertEqual(picked.group.trader.user.username, "moonx_test")

        os.environ["APPLY"] = "1"
        disable_run()
        self.assertFalse(RoutingCascade.objects.filter(merchant=self.moonx).exists())
        trader = Trader.objects.get(user__username="moonx_test")
        self.assertFalse(
            PaymentDetails.objects.filter(group__trader=trader, status=1).exists()
        )
        for ps_name in self.systems:
            moonx_pick = self._pick(self.moonx, ps_name)
            self.assertIsNotNone(moonx_pick, ps_name)
            self.assertEqual(moonx_pick.group.trader_id, self.live.id)
            other = self._pick(self.other, ps_name)
            self.assertEqual(other.group.trader_id, self.live.id)
        default_slots = RoutingCascadeSlot.objects.filter(
            cascade__merchant__isnull=True,
            cascade__payment_system=self.systems["PSB"],
        )
        self.assertEqual(list(default_slots.values_list("trader_id", flat=True)), [self.live.id])
