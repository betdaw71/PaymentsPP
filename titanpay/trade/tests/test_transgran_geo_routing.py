"""PSB / Ozon с cross_border_currency берут реквизит того же гео."""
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
from trade.utils import choose_trader_in


class TransgranGeoRoutingTest(TestCase):
    def setUp(self):
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        Language.objects.create(name="Russian")
        self.traffic = TrafficType.objects.create(name="Standard")
        fields = {"card_number": {}, "phone": {}}
        self.psb = PaymentSystem.objects.create(
            name="PSB",
            currency=self.rub,
            required_fields=fields,
            usdt_exchange_rate=Decimal("90"),
        )
        self.ozon = PaymentSystem.objects.create(
            name="Ozon",
            currency=self.rub,
            required_fields=fields,
            usdt_exchange_rate=Decimal("90"),
        )
        self.vasl = PaymentSystem.objects.create(
            name="Vasl Bank",
            currency=self.rub,
            required_fields=fields,
            usdt_exchange_rate=Decimal("90"),
        )
        team = TraderTeam.objects.create(name="tg-team")
        for ps in (self.psb, self.ozon, self.vasl):
            TraderTeamRates.objects.create(team=team, payment_system=ps, mdr_in=Decimal("5"))
        user = User.objects.create_user(username="tg_trader", password="x")
        self.trader = Trader.objects.create(
            user=user,
            team=team,
            currency=self.rub,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("100000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )

    def _group(self, payment_system, owner):
        group = PaymentDetailsGroup.objects.create(
            trader=self.trader,
            currency=self.rub,
            payment_system=payment_system,
            status=1,
            in_active=True,
            work_type="by_card",
            owner=owner,
            limit_per_period=Decimal("1000000"),
        )
        group.allowed_traffic.add(self.traffic)
        return group

    def _detail(self, group, *, phone, deposit, transgran=False, geo="", bank=""):
        return PaymentDetails.objects.create(
            group=group,
            status=1,
            phone=phone,
            deposit_number=deposit,
            transgran=transgran,
            transgran_geo=geo,
            bank_name=bank or None,
        )

    def _pick(self, payment_system, geo=""):
        detail, _usd, _ps, ok = choose_trader_in(
            Decimal("1500"),
            payment_system,
            self.traffic,
            [],
            0,
            cross_border_currency=geo,
        )
        return detail if ok else None

    def test_group_geo_routes_even_when_detail_geo_is_blank(self):
        group = self._group(self.psb, "PSB GROUP")
        group.transgran = True
        group.transgran_geo = "TJS"
        group.bank_name = "Vasl Bank"
        group.save(update_fields=["transgran", "transgran_geo", "bank_name"])
        detail = self._detail(
            group,
            phone="+992901110010",
            deposit="10000000000000000010",
        )
        picked = self._pick(self.psb, "TJS")
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, detail.id)
        self.assertIsNone(self._pick(self.psb, "UZS"))

    def test_psb_tjs_picks_tjs_requisite_not_uzs(self):
        group = self._group(self.psb, "PSB OWNER")
        tjs = self._detail(
            group,
            phone="+992901110001",
            deposit="10000000000000000001",
            transgran=True,
            geo="TJS",
            bank="Vasl Bank",
        )
        self._detail(
            group,
            phone="+998901110002",
            deposit="10000000000000000002",
            transgran=True,
            geo="UZS",
            bank="Humo",
        )
        picked = self._pick(self.psb, "TJS")
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, tjs.id)

    def test_psb_uzs_picks_uzs_requisite(self):
        group = self._group(self.psb, "PSB OWNER")
        self._detail(
            group,
            phone="+992901110003",
            deposit="10000000000000000003",
            transgran=True,
            geo="TJS",
            bank="Dushanbe City Bank",
        )
        uzs = self._detail(
            group,
            phone="+998901110004",
            deposit="10000000000000000004",
            transgran=True,
            geo="UZS",
            bank="Uzcard",
        )
        picked = self._pick(self.psb, "UZS")
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, uzs.id)

    def test_psb_tjs_still_picks_legacy_vasl_group(self):
        group = self._group(self.vasl, "VASL OWNER")
        legacy = self._detail(
            group,
            phone="+992901110005",
            deposit="10000000000000000005",
        )
        picked = self._pick(self.psb, "TJS")
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, legacy.id)

    def test_psb_uzs_does_not_pick_legacy_vasl_group(self):
        group = self._group(self.vasl, "VASL OWNER")
        self._detail(
            group,
            phone="+992901110006",
            deposit="10000000000000000006",
        )
        self.assertIsNone(self._pick(self.psb, "UZS"))

    def test_psb_without_geo_skips_uzs_transgran(self):
        group = self._group(self.psb, "PSB OWNER")
        self._detail(
            group,
            phone="+998901110007",
            deposit="10000000000000000007",
            transgran=True,
            geo="UZS",
            bank="Humo",
        )
        self.assertIsNone(self._pick(self.psb, ""))

    def test_ozon_tjs_picks_matching_geo(self):
        group = self._group(self.ozon, "OZON OWNER")
        tjs = self._detail(
            group,
            phone="+992901110008",
            deposit="10000000000000000008",
            transgran=True,
            geo="TJS",
            bank="Alif Bank",
        )
        self._detail(
            group,
            phone="+998901110009",
            deposit="10000000000000000009",
            transgran=True,
            geo="UZS",
            bank="Kapitalbank",
        )
        picked = self._pick(self.ozon, "TJS")
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, tjs.id)
