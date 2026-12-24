"""Группа Vasl Bank принимает заявку только с разрешённого банка."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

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
from basics.serializers import PaymentDetailsGroupCreateSerializer
from trade.routing.ps_names import routing_payment_systems
from trade.utils import choose_trader_in


@override_settings(PSB_BANK_PS_NAMES="Vasl Bank,Dushanbe City Bank")
class VaslSenderBankRoutingTest(TestCase):
    def setUp(self):
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        Language.objects.create(name="Russian")
        self.traffic = TrafficType.objects.create(name="Standard")
        fields = {"card_number": {}, "phone": {}}
        self.systems = {}
        for name in ("PSB", "Gazprombank", "Ozon", "TBank", "Vasl Bank", "Dushanbe City Bank"):
            self.systems[name] = PaymentSystem.objects.create(
                name=name,
                currency=self.rub,
                required_fields=fields,
                usdt_exchange_rate=Decimal("90"),
            )
        team = TraderTeam.objects.create(name="vasl-sender-team")
        for ps in self.systems.values():
            TraderTeamRates.objects.create(team=team, payment_system=ps, mdr_in=Decimal("5"))
        user = User.objects.create_user(username="vasl_sender_trader", password="x")
        self.trader = Trader.objects.create(
            user=user,
            team=team,
            currency=self.rub,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("100000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        self.group = PaymentDetailsGroup.objects.create(
            trader=self.trader,
            currency=self.rub,
            payment_system=self.systems["Vasl Bank"],
            status=1,
            in_active=True,
            work_type="by_card",
            owner="VASL OWNER",
            limit_per_period=Decimal("1000000"),
        )
        self.group.allowed_traffic.add(self.traffic)
        self.detail = PaymentDetails.objects.create(
            group=self.group,
            status=1,
            phone="+992901110101",
            deposit_number="10000000000000000101",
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

    def test_default_vasl_group_accepts_gazprom_and_ozon(self):
        self.assertEqual(self._pick(self.systems["Gazprombank"]).id, self.detail.id)
        self.assertEqual(self._pick(self.systems["Ozon"], "TJS").id, self.detail.id)

    def test_restricted_group_skips_unchecked_bank(self):
        self.group.sender_banks_restricted = True
        self.group.allowed_sender_banks = ["PSB", "Uralsib"]
        self.group.save(update_fields=["sender_banks_restricted", "allowed_sender_banks"])
        self.assertIsNone(self._pick(self.systems["Gazprombank"]))
        self.assertIsNone(self._pick(self.systems["Ozon"], "TJS"))
        self.assertEqual(self._pick(self.systems["PSB"]).id, self.detail.id)

    def test_empty_restricted_list_accepts_nothing(self):
        self.group.sender_banks_restricted = True
        self.group.allowed_sender_banks = []
        self.group.save(update_fields=["sender_banks_restricted", "allowed_sender_banks"])
        self.assertIsNone(self._pick(self.systems["PSB"]))

    def test_ozon_and_tbank_route_to_vasl(self):
        ozon_names = {ps.name for ps in routing_payment_systems(self.systems["Ozon"])}
        tbank_names = {ps.name for ps in routing_payment_systems(self.systems["TBank"])}
        self.assertEqual(ozon_names, {"Ozon", "Vasl Bank"})
        self.assertEqual(tbank_names, {"TBank", "Vasl Bank"})

    def test_tbank_uzs_does_not_pick_legacy_tajik_vasl(self):
        self.assertIsNone(self._pick(self.systems["TBank"], "UZS"))

    def test_create_serializer_restricts_vasl_group(self):
        serializer = PaymentDetailsGroupCreateSerializer(data={
            "owner": "NEW VASL",
            "currency": str(self.rub.id),
            "payment_system": str(self.systems["Vasl Bank"].id),
            "allowed_traffic": [str(self.traffic.id)],
            "work_type": "by_card",
            "allowed_sender_banks": ["Gazprom", "Ozon"],
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        group = serializer.save()
        group.trader = self.trader
        group.save(update_fields=["trader"])
        self.assertTrue(group.sender_banks_restricted)
        self.assertEqual(group.allowed_sender_banks, ["Gazprombank", "Ozon"])

    def test_trader_can_update_sender_banks(self):
        client = APIClient()
        client.force_authenticate(self.trader.user)
        response = client.post(
            f"/api/v1/base/details/{self.group.id}/sender-banks/",
            {"allowed_sender_banks": ["PSB", "Gazprombank"]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.group.refresh_from_db()
        self.assertTrue(self.group.sender_banks_restricted)
        self.assertEqual(self.group.allowed_sender_banks, ["PSB", "Gazprombank"])
        self.assertIsNone(self._pick(self.systems["Ozon"], "TJS"))
