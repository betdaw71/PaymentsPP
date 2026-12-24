import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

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
from basics.shell_apply_melbet_smart_whitelist import DEFAULT_IPS
from basics.shell_check_melbet_smart import run
from merchant.models import Merchant, MerchantSolution
from payments.integrations.melbet.models import MelbetIntegrationConfig
from payments.models import RoutingCascade, RoutingCascadeSlot


@override_settings(PAYMENT_PAGE_URL="example.test", DEAL_MARGIN_FILTER_ENABLED="0")
class MelbetSmartReadinessTest(TestCase):
    def setUp(self):
        self.language = Language.objects.create(name="English")
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        self.traffic = TrafficType.objects.create(name="Standard")
        self.psb = PaymentSystem.objects.create(
            name="PSB",
            currency=self.rub,
            required_fields={"phone": {}, "card_number": {}},
            usdt_exchange_rate=Decimal("90"),
            in_on=True,
        )
        self.vasl = PaymentSystem.objects.create(
            name="Vasl Bank",
            currency=self.rub,
            required_fields={"phone": {}, "card_number": {}},
            usdt_exchange_rate=Decimal("90"),
            in_on=True,
        )
        user = User.objects.create_user(username="melbet_smart", password="x")
        self.merchant = Merchant.objects.create(
            user=user,
            language=self.language,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        self.merchant.payment_systems.add(self.psb)
        for ftd in (False, True):
            MerchantSolution.objects.create(
                merchant=self.merchant,
                payment_system=self.psb,
                traffic=self.traffic,
                ftd=ftd,
                status=1,
                mdr_in=Decimal("11"),
                mdr_out=Decimal("11"),
                min_limit_in=Decimal("1000"),
                max_limit_in=Decimal("150000"),
                min_limit_out=Decimal("1000"),
                max_limit_out=Decimal("150000"),
            )
        public_key, secret_key = MelbetIntegrationConfig.generate_keys()
        self.config = MelbetIntegrationConfig.objects.create(
            merchant=self.merchant,
            public_key=public_key,
            secret_key=secret_key,
            active=True,
            whitelist_on=True,
            whitelist_ips=list(DEFAULT_IPS),
            method_map={
                "psb": {"payment_system": "PSB", "currency": "RUB"},
                "psb_rub": {"payment_system": "PSB", "currency": "RUB"},
                "default_rub": {"payment_system": "PSB", "currency": "RUB"},
            },
            default_ftd=False,
        )
        self.trader = self._trader(balance=Decimal("5000"))
        self.group = self._group(self.trader, owner="Said A.")
        self.detail = PaymentDetails.objects.create(
            group=self.group,
            status=1,
            amount=Decimal("100000"),
            phone="+992900001122",
            card_number="9762000011112222",
            bank_name="Vasl Bank",
            deposit_number="1" * 20,
            transgran=True,
            transgran_geo="TJS",
        )
        cascade = RoutingCascade.objects.create(payment_system=self.psb, merchant=None)
        RoutingCascadeSlot.objects.create(cascade=cascade, trader=self.trader, position=0)

    def tearDown(self):
        os.environ.pop("MELBET_SMART_CHECK_AMOUNT", None)
        os.environ.pop("MERCHANT", None)

    def _trader(self, *, balance: Decimal) -> Trader:
        team = TraderTeam.objects.create(name="mnotka-check", rate_in=Decimal("9.5"))
        TraderTeamRates.objects.create(team=team, payment_system=self.psb, mdr_in=Decimal("9.5"), mdr_out=Decimal("2"))
        TraderTeamRates.objects.create(team=team, payment_system=self.vasl, mdr_in=Decimal("9.5"), mdr_out=Decimal("2"))
        user = User.objects.create_user(username="mnotka", password="x")
        return Trader.objects.create(
            user=user,
            team=team,
            language=self.language,
            currency=self.rub,
            balance_usdt=Balance.objects.create(type=0, amount=balance),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            is_boss=True,
            blocked=False,
            manual_mode=True,
            credit_limit=Decimal("0"),
        )

    def _group(self, trader: Trader, *, owner: str) -> PaymentDetailsGroup:
        group = PaymentDetailsGroup.objects.create(
            owner=owner,
            trader=trader,
            currency=self.rub,
            payment_system=self.vasl,
            status=1,
            in_active=True,
            work_type="by_card",
            amount=Decimal("100000"),
            min_amount_in=Decimal("0"),
            max_amount_in=Decimal("999999999"),
            limit_per_period=Decimal("999999999"),
            transgran=True,
            transgran_geo="TJS",
            bank_name="Vasl Bank",
        )
        group.allowed_traffic.add(self.traffic)
        return group

    def test_ready_when_live_vasl_phone_can_be_issued(self):
        before = MelbetIntegrationConfig.objects.get(pk=self.config.pk).updated_at
        result = run()
        self.assertTrue(result["ready"], result)
        self.assertTrue(result["allocated"])
        self.assertEqual(result["trader"], "mnotka")
        self.assertEqual(result["detail_id"], str(self.detail.id))
        self.config.refresh_from_db()
        self.assertEqual(self.config.updated_at, before)
        self.detail.refresh_from_db()
        self.assertEqual(self.detail.phone, "+992900001122")

    def test_not_ready_when_trader_balance_is_empty(self):
        self.trader.balance_usdt.amount = Decimal("0")
        self.trader.balance_usdt.save(update_fields=["amount"])
        result = run()
        self.assertFalse(result["ready"])
        self.assertFalse(result["allocated"])
        self.assertTrue(any("не выдал реквизит" in item for item in result["failed"]))

    def test_not_ready_when_whitelist_is_off(self):
        self.config.whitelist_on = False
        self.config.save(update_fields=["whitelist_on"])
        result = run()
        self.assertFalse(result["ready"])
        self.assertTrue(any("whitelist выключен" in item for item in result["failed"]))

    def test_placeholder_owner_is_not_ready(self):
        self.group.owner = "Vasl Bank recipient"
        self.group.save(update_fields=["owner"])
        result = run()
        self.assertFalse(result["ready"])
        self.assertTrue(any("слот из setup" in item for item in result["failed"]))
