from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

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
from merchant.models import Merchant, MerchantSolution
from payments.integrations.bitwire.models import BitwireIntegrationConfig, BitwireOrderSession
from payments.integrations.bitwire.signing import sign_value
from payments.models import PayInStatus
from trade.models import InOrderStatus, TransactionType


@override_settings(DEAL_MARGIN_FILTER_ENABLED="0", HUMAN_ROUTING_FAIR="0")
class BitwireDepositFlowTest(TestCase):
    def setUp(self):
        language = Language.objects.create(name="English")
        rub = Currency.objects.create(symbol="RUB", name="Ruble")
        self.sbp = PaymentSystem.objects.create(
            name="SBP",
            currency=rub,
            required_fields={"phone": {"regex": r"^.+$", "pattern": "phone"}},
            usdt_exchange_rate=Decimal("90"),
            expired_time_in=timedelta(minutes=15),
            in_on=True,
        )
        traffic = TrafficType.objects.create(name="Standard", risk_level=0)
        user = User.objects.create(username="bitwire", email="bitwire@merchant.local")
        user.set_password("BitwirePass1")
        user.save()
        self.merchant = Merchant.objects.create(
            user=user,
            language=language,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        self.merchant.payment_systems.add(self.sbp)
        MerchantSolution.objects.create(
            merchant=self.merchant,
            payment_system=self.sbp,
            traffic=traffic,
            mdr_in=Decimal("8.5"),
            mdr_out=Decimal("8.5"),
            min_limit_in=Decimal("1000"),
            max_limit_in=Decimal("150000"),
            min_limit_out=Decimal("1000"),
            max_limit_out=Decimal("150000"),
            status=1,
            ftd=False,
        )
        team = TraderTeam.objects.create(name="Bitwire SBP", rate_in=Decimal("6"))
        trader_user = User.objects.create_user("bitwire_trader", "x")
        trader = Trader.objects.create(
            user=trader_user,
            team=team,
            language=language,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("50000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            credit_limit=Decimal("50000"),
            blocked=False,
        )
        TraderTeamRates.objects.create(team=team, payment_system=self.sbp, mdr_in=Decimal("6"), mdr_out=Decimal("2.5"))
        group = PaymentDetailsGroup.objects.create(
            owner="Ivan I.",
            trader=trader,
            currency=rub,
            payment_system=self.sbp,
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
            phone="+79991234567",
            bank_name="Сбербанк",
            sbp_enabled=True,
            sberpay_enabled=False,
        )
        for name in ("New", "In Progress", "Success", "Failed", "Declined"):
            PayInStatus.objects.get_or_create(name=name)
        for name in ("New", "Cannot process", "Money sent by user", "Cancelled", "Expired"):
            InOrderStatus.objects.get_or_create(name=name)
        for name in ("Freeze", "Deposit", "Charge", "Transfer"):
            TransactionType.objects.get_or_create(name=name)
        self.config = BitwireIntegrationConfig.objects.create(
            merchant=self.merchant,
            api_key="shop-key",
            secret_key="s3cr3t",
        )
        self.client = APIClient()

    def _auth(self, signed: str) -> dict:
        response = self.client.post(
            "/api/auth/sign-in",
            {"email": "bitwire@merchant.local", "password": "BitwirePass1"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        token = response.data["token"]
        return {
            "HTTP_X_API_KEY": "shop-key",
            "HTTP_AUTHORIZATION": f"Bearer {token}",
            "HTTP_X_SIGNATURE": sign_value("s3cr3t", signed),
        }

    def test_deposit_allocates_sbp_phone_and_cancel_skips_callback(self):
        internal_id = str(uuid4())
        response = self.client.post(
            "/api/orders/deposit",
            {
                "isSbp": True,
                "operationType": "SBP",
                "amount": "1500.00",
                "currency": "RUB",
                "callbackUrl": "https://api.example.com/api/notifications/provider/demo",
                "internalId": internal_id,
                "userId": "payer-1",
                "userPaymentsCount": 2,
            },
            format="json",
            **self._auth(internal_id),
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["phoneNumber"], "+79991234567")
        self.assertEqual(response.data["issuer"], "sberbank")
        self.assertEqual(response.data["holderName"], "Ivan I.")
        self.assertGreater(Decimal(str(response.data["amountByCurrency"])), 0)
        self.assertGreater(Decimal(str(response.data["currencyRate"])), 0)
        order_id = response.data["orderId"]
        session = BitwireOrderSession.objects.get(internal_id=internal_id)
        self.assertEqual(str(session.pay_in_id), order_id)

        with patch("payments.integrations.bitwire.callbacks.requests.get") as mocked:
            cancel = self.client.post(
                f"/api/orders/{order_id}/cancel",
                **self._auth(order_id),
            )
            self.assertEqual(cancel.status_code, 200, cancel.content)
            session.pay_in.refresh_from_db()
            session.pay_in.send_callback({"status": session.pay_in.status.name})
            mocked.assert_not_called()
        session.refresh_from_db()
        self.assertTrue(session.cancelled_by_provider)
        self.assertEqual(session.pay_in.order.status.name, "Cancelled")
