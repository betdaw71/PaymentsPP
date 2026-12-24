from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import TestCase, TransactionTestCase, override_settings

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
from merchant.models import Merchant, MerchantGeoMdr, MerchantSolution
from payments.deferred_payin import materialize_deferred_payin
from payments.models import PayInStatus, PipayPayInSession
from payments.pipay_client import pipay_method_for
from payments.serializers import PayInInvoiceCreateSerializer, PayInPaymentCreateSerializer
from trade.models import InOrderStatus, TransactionType


PIPAY_VND_RESPONSE = {
    "status": True,
    "result": {
        "id": "pipay-ozon-vnd-1",
        "state": "pending",
        "address": "+84901234567",
        "recipient": "NGUYEN VAN A",
        "bankName": "Vietcombank",
        "method": "m2onvnd",
    },
    "url": "https://pipay.su/pay/ozon-vnd-1",
}


def _payload(amount="5000", order_id=None):
    return {
        "currency": "RUB",
        "ftd": False,
        "payment_system": "Ozon",
        "cross_border_currency": "VND",
        "amount": amount,
        "callback_url": "https://sberobmen.example/cb",
        "success_url": "https://sberobmen.example/ok",
        "failed_url": "https://sberobmen.example/fail",
        "merchant_order_id": order_id or f"sberobmen-vnd-{uuid4().hex[:10]}",
        "client": {"client_id": "sberobmen-player-1"},
    }


@override_settings(
    PIPAY_API_TOKEN="shop-token",
    PIPAY_SECRET="shop-secret",
    PIPAY_MERCHANT_ID="shop-merchant",
    PIPAY_TRADER_USERNAME="pipay",
    PAYMENT_PAGE_URL="avapay.net",
    DEAL_MARGIN_FILTER_ENABLED="1",
    DEAL_MARGIN_MIN_PCT="0.2",
    HUMAN_ROUTING_FAIR="0",
)
class SberObmenOzonVietnamPayinTests(TestCase):
    def setUp(self):
        language = Language.objects.create(name="English")
        rub = Currency.objects.create(symbol="RUB", name="Russian Ruble")
        self.ps = PaymentSystem.objects.create(
            name="Ozon",
            currency=rub,
            required_fields={},
            usdt_exchange_rate=Decimal("100"),
            expired_time_in=timedelta(minutes=15),
            in_on=True,
        )
        traffic = TrafficType.objects.create(name="Standard", risk_level=0)
        merchant_user = User.objects.create_user("SberObmen", "x")
        self.merchant = Merchant.objects.create(
            user=merchant_user,
            language=language,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        self.merchant.payment_systems.add(self.ps)
        MerchantSolution.objects.create(
            merchant=self.merchant,
            payment_system=self.ps,
            traffic=traffic,
            mdr_in=Decimal("10"),
            mdr_out=Decimal("10"),
            min_limit_in=Decimal("100"),
            max_limit_in=Decimal("150000"),
            status=1,
            ftd=False,
        )
        MerchantGeoMdr.objects.create(
            merchant=self.merchant,
            payment_system=self.ps,
            cross_border_currency="VND",
            mdr_in=Decimal("10"),
        )
        team = TraderTeam.objects.create(name="PiPay", rate_in=Decimal("11.2"))
        trader_user = User.objects.create_user("pipay", "x")
        trader = Trader.objects.create(
            user=trader_user,
            team=team,
            language=language,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("50000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            credit_limit=Decimal("50000"),
            blocked=False,
        )
        TraderTeamRates.objects.create(
            team=team,
            payment_system=self.ps,
            mdr_in=Decimal("11.2"),
            mdr_out=Decimal("11.2"),
        )
        group = PaymentDetailsGroup.objects.create(
            owner="PiPay Ozon",
            trader=trader,
            currency=rub,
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
            card_number="4111111111111111",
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
        self.merchant_user = merchant_user

    def test_ozon_vnd_maps_to_pipay_shop_method(self):
        self.assertEqual(pipay_method_for("Ozon", "VND"), ("m2onvnd", "ozon"))

    def test_h2h_asks_pipay_and_returns_vietnam_requisites(self):
        captured = {}

        def fake_create(pay_in):
            picked = pipay_method_for(
                pay_in.payment_system.name,
                pay_in.cross_border_currency,
            )
            captured["method"] = picked[0] if picked else None
            captured["geo"] = pay_in.cross_border_currency
            body = dict(PIPAY_VND_RESPONSE)
            body["_method"] = captured["method"]
            return True, body

        with patch("payments.pipay_client.pipay_create_payment", side_effect=fake_create):
            serializer = PayInPaymentCreateSerializer(
                data=_payload(),
                context={"request": SimpleNamespace(user=self.merchant_user)},
            )
            self.assertTrue(serializer.is_valid(), serializer.errors)
            pay_in = serializer.save()

        pay_in.refresh_from_db()
        self.assertEqual(captured.get("geo"), "VND")
        self.assertEqual(captured.get("method"), "m2onvnd")
        self.assertNotEqual(pay_in.status.name, "Declined")
        self.assertEqual(pay_in.order.payment_details.group.trader.user.username, "pipay")
        session = PipayPayInSession.objects.get(pay_in=pay_in)
        self.assertEqual(session.method_code, "m2onvnd")
        self.assertEqual(session.cross_border_currency, "VND")
        details = serializer.data.get("payment_details") or {}
        self.assertEqual(details.get("phone"), "+84901234567")
        self.assertEqual(details.get("owner"), "NGUYEN VAN A")
        self.assertEqual(details.get("bank"), "Vietcombank")
        self.assertTrue(str(details.get("payment_form_url") or "").startswith("https://pay.avapay.net/"))

    def test_h2h_rejects_tajik_requisites_on_vietnam_order(self):
        def fake_create(pay_in):
            return True, {
                "status": True,
                "result": {
                    "id": "pipay-ozon-vnd-tj",
                    "state": "pending",
                    "address": "+992938814485",
                    "recipient": "KUSRAEVA HALIM",
                    "bankName": "Душанбе Сити Банк",
                    "method": "ozonsbp",
                },
                "url": "https://pipay.su/pay/ozon-vnd-tj",
                "_method": "m2onvnd",
            }

        with patch("payments.pipay_client.pipay_create_payment", side_effect=fake_create):
            serializer = PayInPaymentCreateSerializer(
                data=_payload(order_id="sberobmen-vnd-tajik"),
                context={"request": SimpleNamespace(user=self.merchant_user)},
            )
            self.assertTrue(serializer.is_valid(), serializer.errors)
            pay_in = serializer.save()

        pay_in.refresh_from_db()
        details = serializer.data.get("payment_details") or {}
        self.assertNotEqual(details.get("phone"), "+992938814485")
        self.assertEqual(pay_in.status.name, "Declined")

    def test_deferred_invoice_asks_pipay_when_page_opens(self):
        self.merchant.deferred_invoice = True
        self.merchant.save(update_fields=["deferred_invoice"])
        captured = {}

        def fake_create(pay_in):
            picked = pipay_method_for(
                pay_in.payment_system.name,
                pay_in.cross_border_currency,
            )
            captured["method"] = picked[0] if picked else None
            captured["geo"] = pay_in.cross_border_currency
            body = dict(PIPAY_VND_RESPONSE)
            body["_method"] = captured["method"]
            return True, body

        serializer = PayInInvoiceCreateSerializer(
            data=_payload(order_id="sberobmen-vnd-invoice"),
            context={"request": SimpleNamespace(user=self.merchant_user)},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        pay_in = serializer.save()
        self.assertTrue(pay_in.deferred)
        self.assertIsNone(pay_in.order_id)

        with patch("payments.pipay_client.pipay_create_payment", side_effect=fake_create):
            pay_in = materialize_deferred_payin(pay_in)

        pay_in.refresh_from_db()
        self.assertEqual(captured.get("geo"), "VND")
        self.assertEqual(captured.get("method"), "m2onvnd")
        self.assertNotEqual(pay_in.status.name, "Declined")
        session = PipayPayInSession.objects.get(pay_in=pay_in)
        self.assertEqual(session.method_code, "m2onvnd")
        self.assertEqual(session.create_response["result"]["address"], "+84901234567")

    def test_h2h_accepts_local_vietnam_phone(self):
        def fake_create(pay_in):
            return True, {
                "status": True,
                "result": {
                    "id": "pipay-ozon-vnd-local",
                    "state": "pending",
                    "address": "0901234567",
                    "recipient": "NGUYEN VAN A",
                    "bankName": "Local Bank",
                    "method": "m2onvnd",
                },
                "url": "https://pipay.su/pay/ozon-vnd-local",
                "_method": "m2onvnd",
            }

        with patch("payments.pipay_client.pipay_create_payment", side_effect=fake_create):
            serializer = PayInPaymentCreateSerializer(
                data=_payload(order_id="sberobmen-vnd-local"),
                context={"request": SimpleNamespace(user=self.merchant_user)},
            )
            self.assertTrue(serializer.is_valid(), serializer.errors)
            pay_in = serializer.save()

        pay_in.refresh_from_db()
        self.assertNotEqual(pay_in.status.name, "Declined")
        details = serializer.data.get("payment_details") or {}
        self.assertTrue(details.get("phone"))


@override_settings(
    PIPAY_API_TOKEN="shop-token",
    PIPAY_SECRET="shop-secret",
    PIPAY_MERCHANT_ID="shop-merchant",
    PIPAY_TRADER_USERNAME="pipay",
    PAYMENT_PAGE_URL="avapay.net",
    DEAL_MARGIN_FILTER_ENABLED="1",
    DEAL_MARGIN_MIN_PCT="0.2",
    HUMAN_ROUTING_FAIR="0",
)
class SberObmenOzonVietnamShellTest(TransactionTestCase):
    def setUp(self):
        SberObmenOzonVietnamPayinTests.setUp(self)

    def test_shell_create_runs_outside_testcase_transaction(self):
        from basics.shell_test_sberobmen_ozon_vnd import create_payin

        def fake_create(pay_in):
            body = dict(PIPAY_VND_RESPONSE)
            body["_method"] = "m2onvnd"
            return True, body

        with patch("payments.pipay_client.pipay_create_payment", side_effect=fake_create):
            create_payin(self.merchant)

        session = PipayPayInSession.objects.get(pay_in__merchant=self.merchant)
        self.assertEqual(session.method_code, "m2onvnd")
        self.assertEqual(session.create_response["result"]["address"], "+84901234567")
