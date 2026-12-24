from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from basics.models import (
    Balance,
    Currency,
    PaymentDetails,
    PaymentDetailsGroup,
    PaymentSystem,
    Trader,
    TrafficType,
)
from merchant.models import Merchant, MerchantSolution
from payments.psp_payin import sort_groups_for_routing
from trade.models import InOrder, InOrderStatus
from trade.routing.fair_pick import pick_least_loaded_detail
from trade.routing.human_fair import (
    exclude_overloaded_details,
    should_skip_fair_share,
    sort_human_groups,
)


def _g(username, pk, *, volume="0"):
    trader = SimpleNamespace(user=SimpleNamespace(username=username), team_id=1)
    return SimpleNamespace(
        pk=pk,
        id=pk,
        trader=trader,
        trader_id=pk,
        payment_system_id=1,
        current_volume=Decimal(volume),
    )


class SortHumanGroupsUnitTest(SimpleTestCase):
    def test_fewer_recent_issues_first_even_if_volume_higher(self):
        # Fail-loop: low volume after Expired should NOT win over fewer issues.
        a = _g("resdfe", 1, volume="100")
        b = _g("resdfe1", 2, volume="0")
        load = {
            "1": {"recent": 10, "open": 0},
            "2": {"recent": 60, "open": 0},
        }
        ordered = sort_human_groups([b, a], load_stats=load)
        self.assertEqual([g.trader.user.username for g in ordered], ["resdfe", "resdfe1"])

    def test_open_break_ties(self):
        a = _g("a", 1, volume="0")
        b = _g("b", 2, volume="0")
        load = {
            "1": {"recent": 5, "open": 3},
            "2": {"recent": 5, "open": 0},
        }
        ordered = sort_human_groups([a, b], load_stats=load)
        self.assertEqual(ordered[0].trader.user.username, "b")


class FairShareSkipUnitTest(SimpleTestCase):
    @override_settings(HUMAN_ROUTING_FAIR_SHARE_LEAD=3)
    def test_skips_when_ahead_and_peer_remains(self):
        g = _g("hot", 1)
        peer = _g("cold", 2)
        load = {"1": {"recent": 10}, "2": {"recent": 2}}
        self.assertEqual(
            should_skip_fair_share(
                g, peer_groups=[g, peer], load_stats=load, remaining_peers=[peer]
            ),
            "fair_share",
        )

    @override_settings(HUMAN_ROUTING_FAIR_SHARE_LEAD=3)
    def test_no_skip_when_last_human(self):
        g = _g("hot", 1)
        load = {"1": {"recent": 99}}
        self.assertIsNone(
            should_skip_fair_share(
                g, peer_groups=[g], load_stats=load, remaining_peers=[]
            )
        )


@override_settings(
    PSP_ROUTING_PRIORITY_MAP={"payplat1": 1, "gipay1": 2},
    PSP_ROUTING_SHARE_MAP={},
    HUMAN_ROUTING_FAIR=True,
)
@patch("payments.psp_payin._team_mdr_in_map", return_value={})
class SortGroupsHumanFairTest(SimpleTestCase):
    @patch(
        "trade.routing.human_fair.fetch_group_load_stats",
        return_value={
            "21": {"recent": 5, "open": 0},
            "20": {"recent": 40, "open": 0},
        },
    )
    def test_live_order_by_recent_not_volume(self, _load, _mdr):
        groups = [
            _g("payplat1", 1, volume="0"),
            _g("live_b", 20, volume="0"),
            _g("gipay1", 2, volume="0"),
            _g("live_a", 21, volume="999"),
        ]
        # live_a has fewer recent → first among humans despite high volume
        ordered = sort_groups_for_routing(groups)
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["live_a", "live_b", "payplat1", "gipay1"],
        )


class FairPickAndCapTest(TestCase):
    def setUp(self):
        kzt = Currency.objects.create(name="Tenge", symbol="KZT")
        traffic = TrafficType.objects.create(name="Standard")
        ps = PaymentSystem.objects.create(
            name="C2CKZT",
            currency=kzt,
            required_fields={"card_number": {"regex": r"^\d{16}$", "pattern": "16"}},
            usdt_exchange_rate=Decimal("500"),
        )
        user = User.objects.create_user(username="fair_cap_trader", password="x")
        trader = Trader.objects.create(
            user=user,
            currency=kzt,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("1000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        self.group = PaymentDetailsGroup.objects.create(
            trader=trader,
            currency=kzt,
            payment_system=ps,
            status=1,
            in_active=True,
            work_type="by_card",
            owner="DROP",
        )
        self.busy = PaymentDetails.objects.create(
            group=self.group,
            status=1,
            card_number="4111111111111111",
            deposit_number="00000000000000000001",
        )
        self.idle = PaymentDetails.objects.create(
            group=self.group,
            status=1,
            card_number="4222222222222222",
            deposit_number="00000000000000000002",
        )
        merch_user = User.objects.create_user(username="fair_cap_merch", password="x")
        merchant = Merchant.objects.create(
            user=merch_user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        self.solution = MerchantSolution.objects.create(
            merchant=merchant,
            payment_system=ps,
            traffic=traffic,
            mdr_in=Decimal("6"),
        )
        self.st_new = InOrderStatus.objects.create(name="New")
        for amt in (Decimal("1000"), Decimal("2000")):
            InOrder.objects.create(
                amount=amt,
                usd_amount=Decimal("2"),
                payment_details=self.busy,
                status=self.st_new,
                solution=self.solution,
                arbitrage_comment="",
                pic="https://example.com/x",
                creation_date=timezone.now(),
            )

    def test_pick_prefers_idle(self):
        qs = PaymentDetails.objects.filter(group=self.group, status=1)
        self.assertEqual(pick_least_loaded_detail(qs).id, self.idle.id)

    @override_settings(HUMAN_ROUTING_MAX_OPEN_PER_DETAIL=2)
    def test_exclude_card_with_two_open(self):
        qs = PaymentDetails.objects.filter(group=self.group, status=1)
        filtered = exclude_overloaded_details(qs, max_open=2)
        ids = set(filtered.values_list("id", flat=True))
        self.assertNotIn(self.busy.id, ids)
        self.assertIn(self.idle.id, ids)


@override_settings(
    HUMAN_ROUTING_FAIR=True,
    HUMAN_ROUTING_FAIR_SHARE_LEAD=3,
    HUMAN_ROUTING_MAX_OPEN_PER_DETAIL=2,
    DEAL_MARGIN_FILTER_ENABLED=False,
)
class FairShareFallbackRoutingTest(TestCase):
    def setUp(self):
        from basics.models import Language, TraderTeam, TraderTeamRates

        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        Language.objects.create(name="Russian")
        self.traffic = TrafficType.objects.create(name="Standard")
        self.ps = PaymentSystem.objects.create(
            name="C2C",
            currency=self.rub,
            required_fields={"card_number": {}},
            usdt_exchange_rate=Decimal("90"),
        )
        self.team = TraderTeam.objects.create(name="fair-share-team", max_open_per_detail=2)
        TraderTeamRates.objects.create(team=self.team, payment_system=self.ps, mdr_in=Decimal("5"))
        self.st_new = InOrderStatus.objects.create(name="New")
        self.st_done = InOrderStatus.objects.create(name="Completed")
        merch_user = User.objects.create_user(username="fair_share_merch", password="x")
        merchant = Merchant.objects.create(
            user=merch_user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        self.solution = MerchantSolution.objects.create(
            merchant=merchant,
            payment_system=self.ps,
            traffic=self.traffic,
            mdr_in=Decimal("6"),
        )

    def _trader(self, username):
        user = User.objects.create_user(username=username, password="x")
        return Trader.objects.create(
            user=user,
            team=self.team,
            currency=self.rub,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("100000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )

    def _group(self, trader, owner):
        group = PaymentDetailsGroup.objects.create(
            trader=trader,
            currency=self.rub,
            payment_system=self.ps,
            status=1,
            in_active=True,
            work_type="by_card",
            owner=owner,
            limit_per_period=Decimal("1000000"),
        )
        group.allowed_traffic.add(self.traffic)
        return group

    def _detail(self, group, card, deposit):
        return PaymentDetails.objects.create(
            group=group,
            status=1,
            card_number=card,
            deposit_number=deposit,
        )

    def _orders(self, detail, count, status, amount):
        for _ in range(count):
            InOrder.objects.create(
                amount=amount,
                usd_amount=Decimal("2"),
                payment_details=detail,
                status=status,
                solution=self.solution,
                arbitrage_comment="",
                pic="https://example.com/x",
                creation_date=timezone.now(),
            )

    def _pick(self, ordered_groups):
        from trade.utils import choose_trader_in

        with patch(
            "payments.psp_payin.sort_groups_for_routing",
            return_value=ordered_groups,
        ):
            detail, _usd, _ps, ok = choose_trader_in(
                Decimal("1500"),
                self.ps,
                self.traffic,
                [],
                0,
            )
        return detail if ok else None

    def test_only_trader_keeps_order_when_his_other_group_is_busy(self):
        trader = self._trader("solo_trader")
        hot = self._group(trader, "hot")
        cold = self._group(trader, "cold")
        hot_card = self._detail(hot, "4111111111111111", "10000000000000000001")
        cold_card = self._detail(cold, "4222222222222222", "10000000000000000002")
        self._orders(hot_card, 5, self.st_done, Decimal("900"))
        self._orders(cold_card, 2, self.st_new, Decimal("1100"))

        picked = self._pick([hot, cold])
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, hot_card.id)

    def test_fair_share_returns_to_trader_when_peer_has_no_card(self):
        hot_trader = self._trader("hot_trader")
        cold_trader = self._trader("cold_trader")
        hot = self._group(hot_trader, "hot")
        cold = self._group(cold_trader, "cold")
        hot_card = self._detail(hot, "4333333333333333", "10000000000000000003")
        cold_card = self._detail(cold, "4444444444444444", "10000000000000000004")
        self._orders(hot_card, 5, self.st_done, Decimal("900"))
        self._orders(cold_card, 2, self.st_new, Decimal("1100"))

        picked = self._pick([hot, cold])
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, hot_card.id)

    def test_fair_share_still_prefers_peer_with_free_card(self):
        hot_trader = self._trader("hot_trader")
        cold_trader = self._trader("cold_trader")
        hot = self._group(hot_trader, "hot")
        cold = self._group(cold_trader, "cold")
        hot_card = self._detail(hot, "4555555555555555", "10000000000000000005")
        cold_card = self._detail(cold, "4666666666666666", "10000000000000000006")
        self._orders(hot_card, 5, self.st_done, Decimal("900"))

        picked = self._pick([hot, cold])
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, cold_card.id)


@override_settings(
    HUMAN_ROUTING_FAIR=True,
    DEAL_MARGIN_FILTER_ENABLED=False,
)
class TeamOpenOrderLimitRoutingTest(TestCase):
    def setUp(self):
        from basics.models import Language, TraderTeam, TraderTeamRates

        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        Language.objects.create(name="Russian")
        self.traffic = TrafficType.objects.create(name="Standard")
        self.ps = PaymentSystem.objects.create(
            name="C2C",
            currency=self.rub,
            required_fields={"card_number": {}},
            usdt_exchange_rate=Decimal("90"),
        )
        self.team = TraderTeam.objects.create(name="open-limit-team")
        TraderTeamRates.objects.create(team=self.team, payment_system=self.ps, mdr_in=Decimal("5"))
        self.st_new = InOrderStatus.objects.create(name="New")
        user = User.objects.create_user(username="open_limit_trader", password="x")
        self.trader = Trader.objects.create(
            user=user,
            team=self.team,
            currency=self.rub,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("100000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        self.group = PaymentDetailsGroup.objects.create(
            trader=self.trader,
            currency=self.rub,
            payment_system=self.ps,
            status=1,
            in_active=True,
            work_type="by_card",
            owner="limit",
            limit_per_period=Decimal("1000000"),
        )
        self.group.allowed_traffic.add(self.traffic)
        self.card = PaymentDetails.objects.create(
            group=self.group,
            status=1,
            card_number="4111111111111111",
            deposit_number="10000000000000000011",
        )
        merch_user = User.objects.create_user(username="open_limit_merch", password="x")
        merchant = Merchant.objects.create(
            user=merch_user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        self.solution = MerchantSolution.objects.create(
            merchant=merchant,
            payment_system=self.ps,
            traffic=self.traffic,
            mdr_in=Decimal("6"),
        )

    def _open(self, count):
        for i in range(count):
            InOrder.objects.create(
                amount=Decimal("1000") + i,
                usd_amount=Decimal("2"),
                payment_details=self.card,
                status=self.st_new,
                solution=self.solution,
                arbitrage_comment="",
                pic="https://example.com/x",
                creation_date=timezone.now(),
            )

    def _pick(self):
        from trade.utils import choose_trader_in

        detail, _usd, _ps, ok = choose_trader_in(
            Decimal("1500"),
            self.ps,
            self.traffic,
            [],
            0,
        )
        return detail if ok else None

    def test_default_team_limit_is_four(self):
        self.assertEqual(self.team.max_open_per_detail, 4)
        self._open(3)
        picked = self._pick()
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, self.card.id)

    def test_default_team_limit_blocks_fourth_open_order(self):
        self._open(4)
        self.assertIsNone(self._pick())

    def test_team_setting_two_blocks_second_pair(self):
        self.team.max_open_per_detail = 2
        self.team.save(update_fields=["max_open_per_detail"])
        self._open(2)
        self.assertIsNone(self._pick())
