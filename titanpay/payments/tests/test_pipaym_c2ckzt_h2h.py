from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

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
from merchant.models import Merchant, MerchantSolution
from payments.models import PayInStatus
from payments.serializers import PayInPaymentCreateSerializer
from trade.models import InOrderStatus, TransactionType


def _payload(amount="5567", order_id=None):
    return {
        "currency": "KZT",
        "ftd": False,
        "payment_system": "C2CKZT",
        "amount": amount,
        "callback_url": "https://pipay.su/callback/AVAPAY_C2C_KZ",
        "merchant_order_id": order_id or f"pcf06a55f-test-{uuid4().hex[:10]}i",
        "client": {"client_id": "test-user_pipay"},
    }


@override_settings(
    PIPAYM_C2CKZT_ASTERISK_ONLY="1",
    PIPAYM_C2CKZT_ASTERISK_MERCHANTS="pipaym",
    ASTRUM_TRADER_USERNAME="astrum_kzt",
    C2CKZT_NAME="C2CKZT",
    DEAL_MARGIN_FILTER_ENABLED="0",
    HUMAN_ROUTING_FAIR="0",
)
class PipaymC2ckztH2hTest(TestCase):
    def setUp(self):
        language = Language.objects.create(name="English")
        kzt = Currency.objects.create(symbol="KZT", name="Tenge")
        self.ps = PaymentSystem.objects.create(
            name="C2CKZT",
            currency=kzt,
            required_fields={},
            usdt_exchange_rate=Decimal("525"),
            expired_time_in=timedelta(minutes=15),
            in_on=True,
        )
        traffic = TrafficType.objects.create(name="Standard", risk_level=0)
        m_user = User.objects.create_user("pipaym", "x")
        merchant = Merchant.objects.create(
            user=m_user,
            language=language,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        MerchantSolution.objects.create(
            merchant=merchant,
            payment_system=self.ps,
            traffic=traffic,
            mdr_in=Decimal("0"),
            mdr_out=Decimal("0"),
            min_limit_in=Decimal("100"),
            max_limit_in=Decimal("500000"),
            status=1,
            ftd=False,
        )
        team = TraderTeam.objects.create(name="Astrum KZT", rate_in=Decimal("6"))
        t_user = User.objects.create_user("astrum_kzt", "x")
        trader = Trader.objects.create(
            user=t_user,
            team=team,
            language=language,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("50000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            credit_limit=Decimal("50000"),
            blocked=False,
        )
        TraderTeamRates.objects.create(
            team=team, payment_system=self.ps, mdr_in=Decimal("6"), mdr_out=Decimal("2.5")
        )
        group = PaymentDetailsGroup.objects.create(
            owner="Asterisk C2CKZT",
            trader=trader,
            currency=kzt,
            payment_system=self.ps,
            status=1,
            in_active=True,
            work_type="by_card",
            amount=Decimal("9999999"),
            limit_per_period=Decimal("50000000"),
        )
        group.allowed_traffic.add(traffic)
        PaymentDetails.objects.create(
            group=group,
            status=1,
            amount=Decimal("9999999"),
            card_number="4400430182839016",
            deposit_number="1" * 20,
            sberpay_enabled=False,
            sbp_enabled=False,
        )
        for name in ("New", "In Progress", "Success", "Failed", "Declined"):
            PayInStatus.objects.get_or_create(name=name)
        for name in ("New", "Cannot process", "Money sent by user", "Cancelled"):
            InOrderStatus.objects.get_or_create(name=name)
        for name in ("Freeze", "Deposit", "Charge", "Transfer"):
            TransactionType.objects.get_or_create(name=name)
        self.merchant_user = m_user

    def test_h2h_returns_asterisk_card(self):
        astrum_body = {
            "success": True,
            "result": {
                "innerId": "deal-pipaym-1",
                "requisite": "4400 4301 8283 9016",
                "methodName": "Kaspi",
                "firstName": "IVAN",
                "lastName": "PETROV",
            },
        }
        with patch("payments.astrum_client.astrum_create_payin", return_value=(True, astrum_body)):
            ser = PayInPaymentCreateSerializer(
                data=_payload(),
                context={"request": SimpleNamespace(user=self.merchant_user)},
            )
            self.assertTrue(ser.is_valid(), ser.errors)
            pay_in = ser.save()

        pay_in.refresh_from_db()
        self.assertNotEqual(pay_in.status.name, "Declined")
        trader = pay_in.order.payment_details.group.trader.user.username
        self.assertEqual(trader, "astrum_kzt")
        details = ser.data.get("payment_details") or {}
        self.assertEqual(details.get("card_number"), "4400430182839016")
        self.assertEqual(details.get("bank"), "Kaspi")
