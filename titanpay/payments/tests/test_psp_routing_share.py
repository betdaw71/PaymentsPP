from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from payments.psp_payin import (
    apply_preferred_psp_order,
    get_share_window_hours,
    merchant_psp_priority_map,
    merchant_wants_psp_first,
    parse_routing_share_map,
    pipaym_c2ckzt_asterisk_only,
    sort_groups_for_routing,
)


class _ScriptedRng:
    def __init__(self, values):
        self.values = list(values)

    def random(self):
        if not self.values:
            return 0.0
        return self.values.pop(0)


def _group(username, pk, *, volume="0", team_id=1, ps_id=1):
    trader = SimpleNamespace(
        team_id=team_id,
        user=SimpleNamespace(username=username),
    )
    return SimpleNamespace(
        pk=pk,
        id=pk,
        trader=trader,
        trader_id=pk,
        payment_system_id=ps_id,
        current_volume=Decimal(volume),
    )


class ParseRoutingShareMapTest(SimpleTestCase):
    def test_dict_drops_zero_and_negative(self):
        parsed = parse_routing_share_map({"payplat1": 70, "gipay1": 30, "bitzone1": 0, "x": -1})
        self.assertEqual(parsed["payplat1"], Decimal("70"))
        self.assertEqual(parsed["gipay1"], Decimal("30"))
        self.assertNotIn("bitzone1", parsed)
        self.assertNotIn("x", parsed)

    def test_json_string_and_casefold(self):
        parsed = parse_routing_share_map('{"PayPlat1": "70.5", "gipay1": 29.5}')
        self.assertEqual(parsed["payplat1"], Decimal("70.5"))
        self.assertEqual(parsed["gipay1"], Decimal("29.5"))

    def test_invalid_json_is_empty(self):
        self.assertEqual(parse_routing_share_map("{not json"), {})

    def test_short_psp_names_alias_to_trader_usernames(self):
        parsed = parse_routing_share_map(
            {"payplat1": 45, "gipay": 20, "visionx1": 20, "layerone": 5, "plutus": 10, "patriotpay": 5}
        )
        self.assertEqual(parsed["gipay1"], Decimal("20"))
        self.assertEqual(parsed["layerone1"], Decimal("5"))
        self.assertEqual(parsed["plutus1"], Decimal("10"))
        self.assertEqual(parsed["patriot1"], Decimal("5"))
        self.assertNotIn("gipay", parsed)
        self.assertNotIn("layerone", parsed)
        self.assertNotIn("plutus", parsed)
        self.assertNotIn("patriotpay", parsed)

    @override_settings(PSP_ROUTING_SHARE_WINDOW_HOURS="48")
    def test_window_hours_clamped(self):
        self.assertEqual(get_share_window_hours(), 48)

    @override_settings(PSP_ROUTING_SHARE_WINDOW_HOURS="0")
    def test_window_hours_minimum(self):
        self.assertEqual(get_share_window_hours(), 1)


@override_settings(
    PSP_ROUTING_PRIORITY_MAP={"payplat1": 1, "gipay1": 2, "bitzone1": 3},
    PSP_ROUTING_SHARE_MAP={},
)
@patch("payments.psp_payin._team_mdr_in_map", return_value={})
class SortGroupsForRoutingShareTest(SimpleTestCase):
    def test_empty_share_map_uses_cascade_priority(self, _mdr):
        groups = [
            _group("bitzone1", 3),
            _group("gipay1", 2),
            _group("payplat1", 1),
        ]
        ordered = sort_groups_for_routing(groups, share_volumes={})
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["payplat1", "gipay1", "bitzone1"],
        )

    @override_settings(PSP_ROUTING_SHARE_MAP={"payplat1": 70, "gipay1": 30})
    def test_share_roll_low_picks_payplat_first(self, _mdr):
        groups = [
            _group("payplat1", 1),
            _group("gipay1", 2),
            _group("bitzone1", 3),
        ]
        rng = _ScriptedRng([0.0, 0.0])
        ordered = sort_groups_for_routing(groups, rng=rng)
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["payplat1", "gipay1", "bitzone1"],
        )

    @override_settings(PSP_ROUTING_SHARE_MAP={"payplat1": 70, "gipay1": 30})
    def test_share_roll_high_picks_gipay_first_not_catchup(self, _mdr):
        groups = [
            _group("payplat1", 1),
            _group("gipay1", 2),
            _group("bitzone1", 3),
        ]
        rng = _ScriptedRng([0.99, 0.0])
        ordered = sort_groups_for_routing(
            groups,
            share_volumes={"payplat1": 90, "gipay1": 10},
            rng=rng,
        )
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["gipay1", "payplat1", "bitzone1"],
        )

    @override_settings(PSP_ROUTING_SHARE_MAP={"payplat1": 70, "gipay1": 30})
    def test_history_volume_does_not_force_gipay(self, _mdr):
        groups = [_group("payplat1", 1), _group("gipay1", 2), _group("bitzone1", 3)]
        rng = _ScriptedRng([0.0, 0.0])
        ordered = sort_groups_for_routing(
            groups,
            share_volumes={"payplat1": 10_000_000, "gipay1": 1},
            rng=rng,
        )
        self.assertEqual(ordered[0].trader.user.username, "payplat1")

    @override_settings(PSP_ROUTING_SHARE_MAP={"payplat1": 70, "gipay1": 30})
    def test_missing_provider_share_is_renormalized(self, _mdr):
        groups = [_group("payplat1", 1), _group("bitzone1", 3)]
        ordered = sort_groups_for_routing(groups, rng=_ScriptedRng([0.0]))
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["payplat1", "bitzone1"],
        )

    @override_settings(PSP_ROUTING_SHARE_MAP={"payplat1": 50, "gipay1": 50})
    def test_unweighted_psp_stays_after_weighted(self, _mdr):
        groups = [_group("bitzone1", 3), _group("gipay1", 2), _group("payplat1", 1)]
        rng = _ScriptedRng([0.99, 0.0])
        ordered = sort_groups_for_routing(groups, rng=rng)
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["payplat1", "gipay1", "bitzone1"],
        )


@override_settings(
    PAYPLAT_TRADER_USERNAME="payplat1",
    GIPAY_TRADER_USERNAME="gipay1",
)
class ApplyPreferredPspOrderTest(SimpleTestCase):
    @override_settings(PSP_ROUTING_SHARE_MAP={})
    def test_without_shares_payplat_is_forced_first(self):
        groups = [_group("gipay1", 2), _group("payplat1", 1), _group("bitzone1", 3)]
        ordered = apply_preferred_psp_order(groups)
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["payplat1", "gipay1", "bitzone1"],
        )

    @override_settings(PSP_ROUTING_SHARE_MAP={})
    def test_humans_stay_before_preferred_psp(self):
        groups = [
            _group("live_trader", 9, volume="10"),
            _group("gipay1", 2),
            _group("payplat1", 1),
        ]
        ordered = apply_preferred_psp_order(groups)
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["live_trader", "payplat1", "gipay1"],
        )

    @override_settings(PSP_ROUTING_SHARE_MAP={}, PATRIOTPAY_KGS_TRADER_USERNAME="patriot_local_kgs")
    def test_local_kgs_cascade_is_prisma_payplat_patriot(self):
        groups = [
            _group("patriot_local_kgs", 5),
            _group("gipay1", 2),
            _group("payplat1", 1),
            _group("prisma1", 0),
        ]
        ordered = apply_preferred_psp_order(
            groups, payment_system=SimpleNamespace(name="C2CKGS")
        )
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["prisma1", "payplat1", "patriot_local_kgs"],
        )

    @override_settings(
        PSP_ROUTING_SHARE_MAP={},
        PATRIOTPAY_KGS_TRADER_USERNAME="patriot_local_kgs",
        GIPAY_TRADER_USERNAME="gipay1",
    )
    @patch("payments.psp_payin._team_mdr_in_map", return_value={})
    def test_sort_drops_gipay_on_local_kgs(self, _mdr):
        groups = [
            _group("gipay1", 2),
            _group("patriot_local_kgs", 5),
            _group("payplat1", 1),
            _group("prisma1", 0),
        ]
        ordered = sort_groups_for_routing(
            groups, payment_system=SimpleNamespace(name="QRKGS")
        )
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["prisma1", "payplat1", "patriot_local_kgs"],
        )

    @override_settings(
        PSP_ROUTING_SHARE_MAP={"payplat1": 70, "gipay1": 30},
        PATRIOTPAY_KGS_TRADER_USERNAME="patriot_local_kgs",
        GIPAY_TRADER_USERNAME="gipay1",
    )
    def test_local_kgs_ignores_share_map_and_gipay(self):
        groups = [
            _group("gipay1", 2),
            _group("payplat1", 1),
            _group("prisma1", 0),
            _group("patriot_local_kgs", 5),
        ]
        ordered = apply_preferred_psp_order(
            groups, payment_system=SimpleNamespace(name="PHONEKGS")
        )
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["prisma1", "payplat1", "patriot_local_kgs"],
        )

    @override_settings(PSP_ROUTING_SHARE_MAP={"payplat1": 70, "gipay1": 30})
    def test_with_shares_does_not_reorder(self):
        groups = [_group("gipay1", 2), _group("payplat1", 1), _group("bitzone1", 3)]
        ordered = apply_preferred_psp_order(groups)
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["gipay1", "payplat1", "bitzone1"],
        )


@override_settings(
    PSP_ROUTING_PRIORITY_MAP={"payplat1": 1, "gipay1": 2, "bitzone1": 3},
    PSP_ROUTING_SHARE_MAP={"payplat1": 70, "gipay1": 30},
    PSP_ROUTING_PRIORITY_BY_MERCHANT={
        "pandapay": {
            "patriot1": 1,
            "gipay1": 2,
            "payplat1": 3,
            "prochub1": 4,
            "layerone1": 5,
            "plutus1": 6,
        }
    },
)
@patch("payments.psp_payin._team_mdr_in_map", return_value={})
class MerchantCascadeOverrideTest(SimpleTestCase):
    def test_pandapay_ignores_share_and_uses_custom_order(self, _mdr):
        groups = [
            _group("payplat1", 1),
            _group("plutus1", 6),
            _group("gipay1", 2),
            _group("patriot1", 10),
            _group("prochub1", 4),
            _group("layerone1", 5),
            _group("bitzone1", 3),
        ]
        merchant = SimpleNamespace(user=SimpleNamespace(username="pandapay"))
        ordered = sort_groups_for_routing(groups, merchant=merchant, rng=_ScriptedRng([0.0]))
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            [
                "patriot1",
                "gipay1",
                "payplat1",
                "prochub1",
                "layerone1",
                "plutus1",
                "bitzone1",
            ],
        )

    def test_preferred_order_skipped_for_pandapay(self, _mdr):
        groups = [_group("gipay1", 2), _group("payplat1", 1), _group("patriot1", 10)]
        merchant = SimpleNamespace(user=SimpleNamespace(username="pandapay"))
        sorted_g = sort_groups_for_routing(groups, merchant=merchant)
        ordered = apply_preferred_psp_order(sorted_g, merchant=merchant)
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["patriot1", "gipay1", "payplat1"],
        )

    def test_other_merchant_keeps_share_map(self, _mdr):
        groups = [_group("payplat1", 1), _group("gipay1", 2)]
        merchant = SimpleNamespace(user=SimpleNamespace(username="melbet"))
        ordered = sort_groups_for_routing(
            groups, merchant=merchant, rng=_ScriptedRng([0.99, 0.0])
        )
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["gipay1", "payplat1"],
        )

    def test_live_traders_before_psp(self, _mdr):
        groups = [
            _group("payplat1", 1, volume="0"),
            _group("live_b", 20, volume="50"),
            _group("gipay1", 2, volume="0"),
            _group("live_a", 21, volume="10"),
        ]
        ordered = sort_groups_for_routing(groups, rng=_ScriptedRng([0.0, 0.0]))
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["live_a", "live_b", "payplat1", "gipay1"],
        )


@override_settings(
    PSP_ROUTING_PRIORITY_MAP={"patriot1": 1, "gipay1": 2},
    PSP_ROUTING_SHARE_MAP={"patriot1": 70, "gipay1": 30},
    PSP_ROUTING_PRIORITY_BY_MERCHANT={"mostbet": {"patriot1": 1}},
    PSP_ROUTING_PSP_FIRST_MERCHANTS="mostbet",
)
@patch("payments.psp_payin._team_mdr_in_map", return_value={})
class MostbetPatriotThenTradersTest(SimpleTestCase):
    def test_mostbet_wants_psp_first(self, _mdr):
        merchant = SimpleNamespace(user=SimpleNamespace(username="mostbet"))
        self.assertTrue(merchant_wants_psp_first(merchant))
        self.assertFalse(
            merchant_wants_psp_first(SimpleNamespace(user=SimpleNamespace(username="pandapay")))
        )

    def test_mostbet_patriot_then_live_only_mapped_psp(self, _mdr):
        groups = [
            _group("live_b", 20, volume="50"),
            _group("gipay1", 2, volume="0"),
            _group("patriot1", 1, volume="0"),
            _group("live_a", 21, volume="10"),
            _group("payplat1", 3, volume="0"),
        ]
        merchant = SimpleNamespace(user=SimpleNamespace(username="mostbet"))
        ordered = sort_groups_for_routing(groups, merchant=merchant)
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["patriot1", "live_a", "live_b"],
        )

    def test_other_merchant_still_humans_first(self, _mdr):
        groups = [
            _group("patriot1", 1, volume="0"),
            _group("live_a", 21, volume="10"),
        ]
        merchant = SimpleNamespace(user=SimpleNamespace(username="melbet"))
        ordered = sort_groups_for_routing(
            groups, merchant=merchant, rng=_ScriptedRng([0.0])
        )
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["live_a", "patriot1"],
        )

    @override_settings(HUMAN_ROUTING_FAIR="0")
    def test_aggrepay_asterisk_then_live_traders(self, _mdr):
        groups = [
            _group("resdfe1", 22, volume="0"),
            _group("payplat1", 3, volume="0"),
            _group("astrum_kzt", 1, volume="0"),
            _group("resdfe", 21, volume="0"),
            _group("gipay1", 2, volume="0"),
        ]
        merchant = SimpleNamespace(user=SimpleNamespace(username="aggrepay"))
        ordered = sort_groups_for_routing(groups, merchant=merchant)
        self.assertEqual(
            [g.trader.user.username for g in ordered],
            ["astrum_kzt", "resdfe", "resdfe1"],
        )
        self.assertTrue(merchant_wants_psp_first(merchant))


@override_settings(
    HUMAN_ROUTING_FAIR="0",
    C2CKZT_NAME="C2CKZT",
    ASTRUM_TRADER_USERNAME="astrum_kzt",
    PIPAYM_C2CKZT_ASTERISK_ONLY="1",
    PIPAYM_C2CKZT_ASTERISK_MERCHANTS="pipaym",
    PSP_ROUTING_PRIORITY_BY_MERCHANT={},
)
@patch("payments.psp_payin._team_mdr_in_map", return_value={})
class PipaymC2ckztAsteriskOnlyTest(SimpleTestCase):
    def test_only_asterisk_no_humans_no_other_psp(self, _mdr):
        c2ckzt = SimpleNamespace(name="C2CKZT")
        merchant = SimpleNamespace(user=SimpleNamespace(username="pipaym"))
        self.assertTrue(pipaym_c2ckzt_asterisk_only(merchant, c2ckzt))
        self.assertEqual(merchant_psp_priority_map(merchant, payment_system=c2ckzt), {"astrum_kzt": 1})
        self.assertTrue(merchant_wants_psp_first(merchant, payment_system=c2ckzt))
        groups = [
            _group("live_a", 21, volume="10"),
            _group("payplat1", 3, volume="0"),
            _group("gipay1", 2, volume="0"),
            _group("astrum_kzt", 1, volume="0"),
            _group("patriot1", 4, volume="0"),
        ]
        ordered = sort_groups_for_routing(groups, merchant=merchant, payment_system=c2ckzt)
        self.assertEqual([g.trader.user.username for g in ordered], ["astrum_kzt"])

    def test_psb_is_not_forced_to_asterisk(self, _mdr):
        psb = SimpleNamespace(name="PSB")
        merchant = SimpleNamespace(user=SimpleNamespace(username="pipaym"))
        self.assertFalse(pipaym_c2ckzt_asterisk_only(merchant, psb))
        mapping = merchant_psp_priority_map(merchant, payment_system=psb) or {}
        self.assertNotEqual(mapping, {"astrum_kzt": 1})
