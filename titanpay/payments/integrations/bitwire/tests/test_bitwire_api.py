import hashlib
import hmac
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from basics.models import Balance, Currency, Language, PaymentSystem, TrafficType
from merchant.models import Merchant, MerchantSolution
from payments.integrations.bitwire.models import BitwireIntegrationConfig, BitwireOrderSession
from payments.integrations.bitwire.signing import sign_value
from payments.models import PayIn, PayInStatus


def _sign(secret: str, value: str) -> str:
    return hmac.new(secret.encode(), value.encode(), hashlib.sha256).hexdigest()


class BitwireProtocolTest(TestCase):
    def setUp(self):
        Language.objects.create(name="English")
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        TrafficType.objects.create(name="Standard")
        self.sbp = PaymentSystem.objects.create(
            name="SBP",
            currency=self.rub,
            required_fields={"phone": {"regex": r"^.+$", "pattern": "phone"}},
            usdt_exchange_rate=Decimal("90"),
        )
        PaymentSystem.objects.create(
            name="C2C",
            currency=self.rub,
            required_fields={"card_number": {"regex": r"^\d+$", "pattern": "card"}},
            usdt_exchange_rate=Decimal("90"),
        )
        user = User.objects.create(username="bitwire", email="bitwire@merchant.local")
        user.set_password("BitwirePass1")
        user.save()
        balance = Balance.objects.create(type=0, amount=Decimal("1500.50"))
        frozen = Balance.objects.create(type=1, amount=Decimal("0"))
        self.merchant = Merchant.objects.create(user=user, language=Language.objects.get(name="English"), balance=balance, frozen_balance=frozen)
        self.merchant.payment_systems.add(self.sbp)
        MerchantSolution.objects.create(
            merchant=self.merchant,
            payment_system=self.sbp,
            traffic=TrafficType.objects.get(name="Standard"),
            ftd=False,
            status=1,
            mdr_in=Decimal("8.5"),
            min_limit_in=Decimal("1000"),
            max_limit_in=Decimal("150000"),
        )
        self.config = BitwireIntegrationConfig.objects.create(
            merchant=self.merchant,
            api_key="shop-key",
            secret_key="s3cr3t",
        )
        PayInStatus.objects.get_or_create(name="New")
        self.client = APIClient()

    def _token(self) -> str:
        response = self.client.post(
            "/api/auth/sign-in",
            {"email": "bitwire@merchant.local", "password": "BitwirePass1"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.data["token"])
        return response.data["token"]

    def _headers(self, token: str, signed: str) -> dict:
        return {
            "HTTP_X_API_KEY": "shop-key",
            "HTTP_AUTHORIZATION": f"Bearer {token}",
            "HTTP_X_SIGNATURE": _sign("s3cr3t", signed),
        }

    def test_sign_in_rejects_bad_password(self):
        response = self.client.post(
            "/api/auth/sign-in",
            {"email": "bitwire@merchant.local", "password": "wrong"},
            format="json",
        )
        self.assertEqual(response.status_code, 401)

    def test_worked_signature_example(self):
        internal_id = "0b9f7c1e-4c1a-4e44-9d55-6a1f0e3d2b7a"
        self.assertEqual(sign_value("s3cr3t", internal_id), _sign("s3cr3t", internal_id))
        self.assertEqual(len(sign_value("s3cr3t", internal_id)), 64)

    def test_balance_returns_usdt_amount(self):
        token = self._token()
        response = self.client.get("/api/orders/balance", **self._headers(token, "shop-key"))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["balance"], "1500.50")

    def test_balance_rejects_bad_signature(self):
        token = self._token()
        headers = self._headers(token, "shop-key")
        headers["HTTP_X_SIGNATURE"] = "00" * 32
        response = self.client.get("/api/orders/balance", **headers)
        self.assertEqual(response.status_code, 401)

    def test_deposit_returns_phone_requisites(self):
        token = self._token()
        internal_id = "0b9f7c1e-4c1a-4e44-9d55-6a1f0e3d2b7a"
        status = PayInStatus.objects.get(name="New")
        pay_in = PayIn.objects.create(
            amount=Decimal("1500.00"),
            currency=self.rub,
            payment_system=self.sbp,
            merchant_order_id=internal_id,
            callback_url="https://api.example.com/callback",
            merchant=self.merchant,
            status=status,
        )

        def _fake_create(config, payload):
            BitwireOrderSession.objects.create(
                config=config,
                pay_in=pay_in,
                internal_id=payload["internalId"],
                operation_type="SBP",
                callback_url=payload["callbackUrl"],
            )
            return {
                "orderId": str(pay_in.id),
                "phoneNumber": "+79991234567",
                "holderName": "Ivan I.",
                "issuer": "sberbank",
                "amount": 1500.0,
                "amountByCurrency": 15.71,
                "currencyRate": 95.48,
                "timeExpires": "2026-12-18T12:30:00Z",
            }

        with patch("payments.integrations.bitwire.views.create_deposit", side_effect=_fake_create):
            response = self.client.post(
                "/api/orders/deposit",
                {
                    "isSbp": True,
                    "operationType": "SBP",
                    "amount": "1500.00",
                    "currency": "RUB",
                    "callbackUrl": "https://api.example.com/callback",
                    "internalId": internal_id,
                },
                format="json",
                **self._headers(token, internal_id),
            )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["phoneNumber"], "+79991234567")
        self.assertEqual(response.data["issuer"], "sberbank")
        self.assertGreater(response.data["currencyRate"], 0)
        self.assertGreater(response.data["amountByCurrency"], 0)

    def test_deposit_rejects_signature_of_another_id(self):
        token = self._token()
        response = self.client.post(
            "/api/orders/deposit",
            {
                "operationType": "SBP",
                "isSbp": True,
                "amount": "1500.00",
                "currency": "RUB",
                "callbackUrl": "https://api.example.com/callback",
                "internalId": "0b9f7c1e-4c1a-4e44-9d55-6a1f0e3d2b7a",
            },
            format="json",
            **self._headers(token, "another-id"),
        )
        self.assertEqual(response.status_code, 401)
