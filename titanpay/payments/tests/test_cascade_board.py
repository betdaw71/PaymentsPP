import uuid
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase

from basics.models import Balance, Currency, PaymentDetailsGroup, PaymentSystem, Trader
from merchant.models import Merchant
from payments.cascade_board import keep_c2ckzt_astrum, order_groups_by_positions
from payments.models import RoutingCascade, RoutingCascadeSlot
from payments.psp_payin import sort_groups_for_routing


def _group(username, trader_id, team_id=None):
    trader = SimpleNamespace(user=SimpleNamespace(username=username), team_id=team_id)
    return SimpleNamespace(pk=uuid.uuid4(), trader=trader, trader_id=trader_id)


class OrderGroupsByPositionsTest(SimpleTestCase):
    def test_psp_then_team_drops_unlisted(self):
        psp_id = uuid.uuid4()
        team_id = uuid.uuid4()
        groups = [
            _group("trader_a", uuid.uuid4(), team_id),
            _group("prochub1", psp_id),
            _group("trader_b", uuid.uuid4(), uuid.uuid4()),
            _group("trader_a2", uuid.uuid4(), team_id),
        ]
        ordered = order_groups_by_positions(groups, {psp_id: 1}, {team_id: 2})
        self.assertEqual(
            [group.trader.user.username for group in ordered],
            ["prochub1", "trader_a", "trader_a2"],
        )

    def test_c2ckzt_saved_cascade_still_asks_astrum(self):
        gipay_id = uuid.uuid4()
        astrum_id = uuid.uuid4()
        groups = [
            _group("gipay1", gipay_id),
            _group("astrum_kzt", astrum_id),
        ]
        ordered = order_groups_by_positions(groups, {gipay_id: 1}, {})
        self.assertEqual([group.trader.user.username for group in ordered], ["gipay1"])
        kept = keep_c2ckzt_astrum(
            ordered,
            groups,
            SimpleNamespace(name="C2CKZT"),
        )
        self.assertEqual(
            [group.trader.user.username for group in kept],
            ["gipay1", "astrum_kzt"],
        )

    def test_other_method_saved_cascade_still_drops_unlisted(self):
        gipay_id = uuid.uuid4()
        groups = [
            _group("gipay1", gipay_id),
            _group("astrum_kzt", uuid.uuid4()),
        ]
        ordered = order_groups_by_positions(groups, {gipay_id: 1}, {})
        kept = keep_c2ckzt_astrum(ordered, groups, SimpleNamespace(name="C2C"))
        self.assertEqual([group.trader.user.username for group in kept], ["gipay1"])


class SavedC2ckztCascadeKeepsAstrumTest(TestCase):
    def setUp(self):
        kzt = Currency.objects.create(name="Tenge", symbol="KZT")
        self.ps = PaymentSystem.objects.create(
            name="C2CKZT",
            currency=kzt,
            required_fields={},
            usdt_exchange_rate=Decimal("525"),
            in_on=True,
        )
        self.gipay = self._trader("gipay1", kzt)
        self.astrum = self._trader("astrum_kzt", kzt)
        self.gipay_group = self._group(self.gipay, kzt)
        self.astrum_group = self._group(self.astrum, kzt)
        cascade = RoutingCascade.objects.create(payment_system=self.ps, merchant=None)
        RoutingCascadeSlot.objects.create(cascade=cascade, trader=self.gipay, position=1)

    def _trader(self, username, currency):
        user = User.objects.create_user(username, "x")
        return Trader.objects.create(
            user=user,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("50000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            currency=currency,
            blocked=False,
        )

    def _group(self, trader, currency):
        return PaymentDetailsGroup.objects.create(
            owner=trader.user.username,
            trader=trader,
            currency=currency,
            payment_system=self.ps,
            status=1,
            in_active=True,
            work_type="by_card",
            amount=Decimal("9999999"),
            limit_per_period=Decimal("50000000"),
        )

    def test_saved_cascade_without_astrum_still_routes_to_astrum(self):
        groups = list(
            PaymentDetailsGroup.objects.filter(payment_system=self.ps).select_related(
                "trader", "trader__user", "trader__team"
            )
        )
        ordered = sort_groups_for_routing(groups, payment_system=self.ps)
        self.assertEqual(
            [group.trader.user.username for group in ordered],
            ["gipay1", "astrum_kzt"],
        )

    def test_c2ckzt_asks_fynzah_before_the_saved_cascade(self):
        fynzah = self._trader("fynzah", self.ps.currency)
        self._group(fynzah, self.ps.currency)
        groups = list(
            PaymentDetailsGroup.objects.filter(payment_system=self.ps).select_related(
                "trader", "trader__user", "trader__team"
            )
        )
        ordered = sort_groups_for_routing(groups, payment_system=self.ps)
        self.assertEqual(
            [group.trader.user.username for group in ordered],
            ["fynzah", "gipay1", "astrum_kzt"],
        )

    def test_pandapay_override_without_astrum_still_routes_to_astrum(self):
        user = User.objects.create_user("pandapay", "x")
        merchant = Merchant.objects.create(user=user)
        cascade = RoutingCascade.objects.create(payment_system=self.ps, merchant=merchant)
        RoutingCascadeSlot.objects.create(cascade=cascade, trader=self.gipay, position=1)
        groups = list(
            PaymentDetailsGroup.objects.filter(payment_system=self.ps).select_related(
                "trader", "trader__user", "trader__team"
            )
        )
        ordered = sort_groups_for_routing(
            groups, merchant=merchant, payment_system=self.ps
        )
        self.assertEqual(
            [group.trader.user.username for group in ordered],
            ["gipay1", "astrum_kzt"],
        )
