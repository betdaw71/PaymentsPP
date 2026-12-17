"""PSB routes like C2C/Sber and returns card requisites."""
from decimal import Decimal
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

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
from titanpay.settings import PSB_NAME
from trade.routing.base import route
from trade.routing.sber import SberRouting


class PsbRoutingTests(TestCase):
    def setUp(self):
        self.lang = Language.objects.create(name="English")
        self.rub = Currency.objects.create(symbol="RUB", name="Russian Ruble")
        self.ps = PaymentSystem.objects.create(
            name=PSB_NAME,
            currency=self.rub,
            required_fields={"card_number": {"regex": r"^\d{16}$", "pattern": "16 digits"}},
            usdt_exchange_rate=Decimal("100"),
        )
        self.traffic = TrafficType.objects.create(name="Standard", risk_level=0)
        self.team = TraderTeam.objects.create(name="PSB Test")
        TraderTeamRates.objects.create(team=self.team, payment_system=self.ps, mdr_in=Decimal("5"), mdr_out=Decimal("5"))
        user = User.objects.create_user(username="psb_test", password="x")
        bal = Balance.objects.create(type=0, amount=Decimal("50000"))
        fr = Balance.objects.create(type=1, amount=Decimal("0"))
        self.trader = Trader.objects.create(
            user=user,
            language=self.lang,
            team=self.team,
            balance_usdt=bal,
            frozen_balance_usdt=fr,
            currency=self.rub,
            is_boss=True,
        )
        self.group = PaymentDetailsGroup.objects.create(
            owner="PSB Test Drop",
            trader=self.trader,
            currency=self.rub,
            payment_system=self.ps,
            status=1,
            amount=Decimal("999999"),
            in_active=True,
            out_active=False,
            work_type="by_card",
            limit_per_period=Decimal("999999"),
            auto_live=timezone.now(),
        )
        self.group.allowed_traffic.add(self.traffic)
        self.detail = PaymentDetails.objects.create(
            group=self.group,
            status=1,
            amount=Decimal("999999"),
            card_number="2200123456789012",
            deposit_number="12345678901234567890",
            sberpay_enabled=False,
            sbp_enabled=False,
        )

    def test_route_psb_uses_sber_routing(self):
        router = route(self.ps)
        self.assertIsInstance(router, SberRouting)

    def test_choose_detail_in_returns_psb_card(self):
        router = route(self.ps)
        chosen = router.choose_detail_in(
            amount=Decimal("5000"),
            usd_amount=Decimal("50"),
            payment_system=self.ps,
            traffic_type=self.traffic,
            active_orders=[],
            client_deposit_count=0,
        )
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen.id, self.detail.id)
        self.assertEqual(chosen.card_number, "2200123456789012")
