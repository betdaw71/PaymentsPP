"""Fynzah NSPK link selection, signature and the 1xbet deposit field."""
import hashlib
import hmac
import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from payments.fynzah_client import (
    fynzah_map_requisite,
    fynzah_payment_link,
    fynzah_signature_ok,
    fynzah_webhook_outcome,
)
from payments.integrations.melbet.services import deposit_response


NSPK = "https://qr.nspk.ru/AS100000000000000000000000000000"
PAGE = "https://paayzen.com/pay/provider-1"


class FynzahRoutingTests(SimpleTestCase):
    def test_trader_is_a_psp(self):
        from payments.fynzah_client import is_fynzah_trader
        from payments.psp_payin import is_psp_trader, psp_trader_usernames

        trader = SimpleNamespace(user=SimpleNamespace(username="fynzah"))
        self.assertTrue(is_fynzah_trader(trader))
        self.assertTrue(is_psp_trader(trader))
        self.assertIn("fynzah", psp_trader_usernames())


class FynzahLinkTests(SimpleTestCase):
    def test_nspk_address_wins_over_shop_page(self):
        payload = {
            "status": True,
            "result": {"id": "p1", "state": "pending", "address": NSPK, "bankName": "СБП", "recipient": "IVAN"},
            "url": PAGE,
        }
        self.assertEqual(fynzah_payment_link(payload), NSPK)
        req = fynzah_map_requisite(payload)
        self.assertEqual(req["payment_form_url"], NSPK)
        self.assertEqual(req["qr_payload"], NSPK)
        self.assertEqual(req["owner"], "IVAN")
        self.assertEqual(req["bank"], "СБП")
        self.assertTrue(req["qr_image_url"].startswith("data:image/png;base64,"))

    def test_shop_page_when_address_is_not_a_link(self):
        payload = {"status": True, "result": {"address": "+79990001122", "bank": "044"}, "url": PAGE}
        self.assertEqual(fynzah_payment_link(payload), PAGE)
        req = fynzah_map_requisite(payload)
        self.assertEqual(req["payment_form_url"], PAGE)
        self.assertEqual(req["bank"], "044")

    def test_empty_without_any_link(self):
        self.assertEqual(fynzah_payment_link({"status": True, "result": {"state": "created", "address": None}}), "")
        self.assertEqual(fynzah_map_requisite({"result": {"state": "created"}}), {})


@override_settings(FYNZAH_SECRET="shop-secret")
class FynzahWebhookTests(SimpleTestCase):
    def test_signature_matches_raw_body(self):
        raw = b'{"id":"p1","orderId":"o1","state":"finished","status":true}'
        good = hmac.new(b"shop-secret", raw, hashlib.sha256).hexdigest()
        self.assertTrue(fynzah_signature_ok(raw, good))
        self.assertFalse(fynzah_signature_ok(raw, "ab"))
        self.assertFalse(fynzah_signature_ok(raw, ""))

    def test_finished_is_success_and_expired_is_fail(self):
        self.assertEqual(fynzah_webhook_outcome({"state": "finished", "status": True}), "success")
        self.assertEqual(fynzah_webhook_outcome({"state": "finished", "status": False}), None)
        self.assertEqual(fynzah_webhook_outcome({"state": "expired", "status": False}), "fail")
        self.assertEqual(fynzah_webhook_outcome({"state": "pending", "status": True}), None)


class FynzahDepositFieldTests(SimpleTestCase):
    def test_deposit_redirects_to_fynzah_link(self):
        pay_in = SimpleNamespace(id="11111111-1111-1111-1111-111111111111", payment_system=SimpleNamespace(name="NSPKQR"))
        page = "https://pay.avapay.net/11111111-1111-1111-1111-111111111111"
        provider = "https://payment-secure.com/pay/p9a1123d7-3345-49c3-aa62-1f2c25660325a"
        with patch("payments.integrations.melbet.services.generate_link", return_value=page), patch(
            "payments.psp_payin.requisite_for_payin",
            return_value={"payment_form_url": provider},
        ):
            body = deposit_response(pay_in)
        self.assertEqual(body["redirect_url"], provider)
        self.assertEqual(body["destination_account_number"], provider)
        self.assertNotIn("pay.avapay.net", body["redirect_url"])

    def test_nspk_deposit_without_provider_link_fails(self):
        from payments.integrations.melbet.services import MelbetServiceError

        pay_in = SimpleNamespace(id="11111111-1111-1111-1111-111111111111", payment_system=SimpleNamespace(name="NSPKQR"))
        with patch("payments.integrations.melbet.services.generate_link", return_value="https://pay.avapay.net/x"), patch(
            "payments.psp_payin.requisite_for_payin",
            return_value={},
        ):
            with self.assertRaises(MelbetServiceError):
                deposit_response(pay_in)

    def test_deposit_skips_link_that_is_our_page(self):
        page = "https://pay.avapay.net/22222222-2222-2222-2222-222222222222"
        pay_in = SimpleNamespace(id="22222222-2222-2222-2222-222222222222", payment_system=SimpleNamespace(name="TBank"))
        with patch("payments.integrations.melbet.services.generate_link", return_value=page), patch(
            "payments.psp_payin.requisite_for_payin",
            return_value={"payment_form_url": page + "/"},
        ):
            body = deposit_response(pay_in)
        self.assertNotIn("destination_account_number", body)


class FynzahPaymentPageRedirectTests(TestCase):
    def test_nspk_pay_page_redirects_to_fynzah_link(self):
        from basics.models import Balance, Currency, PaymentSystem
        from merchant.models import Merchant
        from payments.models import FynzahPayInSession, PayIn, PayInStatus
        from payments.payment_page import payment_page

        rub = Currency.objects.create(name="Ruble", symbol="RUB")
        ps = PaymentSystem.objects.create(
            name="NSPKQR",
            currency=rub,
            required_fields={"qr_payload": {}},
            usdt_exchange_rate=Decimal("90"),
        )
        user = User.objects.create_user(username="1xbet", password="x")
        merchant = Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        status = PayInStatus.objects.create(name="In Progress")
        pay_in = PayIn.objects.create(
            id=uuid4(),
            amount=Decimal("3050"),
            currency=rub,
            payment_system=ps,
            merchant_order_id="nspk-redirect",
            callback_url="https://merchant.example/cb",
            status=status,
            merchant=merchant,
        )
        provider = "https://payment-secure.com/pay/p9a1123d7-3345-49c3-aa62-1f2c25660325a"
        FynzahPayInSession.objects.create(
            pay_in=pay_in,
            external_id=str(pay_in.id),
            provider_payment_id="p9",
            create_response={"status": True, "result": {"address": provider}},
        )
        response = payment_page(RequestFactory().get(f"/{pay_in.id}/"), pay_in.id)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], provider)


class FynzahCreateBodyTests(SimpleTestCase):
    @override_settings(
        FYNZAH_API_TOKEN="token",
        FYNZAH_SECRET="shop-secret",
        FYNZAH_MERCHANT_ID="M_FYN",
        FYNZAH_NSPK_METHOD="nspk",
        FYNZAH_API_BASE="https://paayzen.com",
        PUBLIC_API_URL="https://api.avapay.net",
    )
    def test_create_signs_compact_json_and_stores_the_link(self):
        from payments.fynzah_client import fynzah_create_payment

        captured = {}

        class Response:
            status_code = 200

            def json(self):
                return {"status": True, "result": {"id": "pz1", "state": "pending", "address": NSPK}, "url": PAGE}

        def fake_post(url, data, headers, timeout):
            captured["url"] = url
            captured["data"] = data
            captured["headers"] = headers
            captured["timeout"] = timeout
            return Response()

        pay_in = SimpleNamespace(
            id="33333333-3333-3333-3333-333333333333",
            amount=1500,
            client=SimpleNamespace(client_id="player-9", phone="+79990001122", email=""),
            order=SimpleNamespace(solution=SimpleNamespace(ftd=False)),
        )
        with patch("payments.fynzah_client.requests.post", side_effect=fake_post):
            payload = fynzah_create_payment(pay_in, client_ip="203.0.113.8")
        self.assertEqual(payload["result"]["address"], NSPK)
        self.assertEqual(captured["url"], "https://paayzen.com/api/v2/payments")
        body = json.loads(captured["data"])
        self.assertEqual(body["method"], "nspk")
        self.assertEqual(body["merchantId"], "M_FYN")
        self.assertEqual(body["payer"]["phone"], "+79990001122")
        self.assertEqual(body["payer"]["email"], "player-9@payer.avapay.net")
        self.assertEqual(body["payer"]["type"], "std")
        self.assertEqual(body["callbackUri"], "https://api.avapay.net/api/v1/webhooks/psp/fynzah/")
        expected = hmac.new(b"shop-secret", captured["data"], hashlib.sha256).hexdigest()
        self.assertEqual(captured["headers"]["Signature"], expected)
        self.assertEqual(captured["headers"]["Authorization"], "Bearer token")
        self.assertNotIn(b"shop-secret", captured["data"])
        self.assertEqual(body["currency"], "RUB")

    @override_settings(
        FYNZAH_API_TOKEN="token",
        FYNZAH_SECRET="shop-secret",
        FYNZAH_MERCHANT_ID="M_FYN",
        FYNZAH_C2CKZT_METHOD="m2c_c2c_kz",
        FYNZAH_API_BASE="https://paayzen.com",
        PUBLIC_API_URL="https://api.avapay.net",
        C2CKZT_NAME="C2CKZT",
    )
    def test_c2ckzt_asks_for_the_kzt_card(self):
        from payments.fynzah_client import fynzah_create_payment, fynzah_requisite_for_payin

        captured = {}

        class Response:
            status_code = 200

            def json(self):
                return {
                    "status": True,
                    "result": {
                        "id": "kz1",
                        "state": "pending",
                        "address": "+77015550101",
                        "card": "4400430012345678",
                        "bankName": "Kaspi Bank",
                        "recipient": "AIGERIM",
                    },
                    "url": PAGE,
                }

        def fake_post(url, data, headers, timeout):
            captured["data"] = data
            return Response()

        pay_in = SimpleNamespace(
            id="44444444-4444-4444-4444-444444444444",
            amount=Decimal("15000"),
            currency=SimpleNamespace(symbol="KZT"),
            payment_system=SimpleNamespace(name="C2CKZT", currency=SimpleNamespace(symbol="KZT")),
            client=SimpleNamespace(client_id="player-kzt", phone="", email=""),
            order=None,
            fynzah_session=None,
        )
        with patch("payments.fynzah_client.requests.post", side_effect=fake_post):
            payload = fynzah_create_payment(pay_in)
        body = json.loads(captured["data"])
        self.assertEqual(body["method"], "m2c_c2c_kz")
        self.assertEqual(body["currency"], "KZT")
        self.assertEqual(body["amount"], 15000)
        pay_in.fynzah_session = SimpleNamespace(create_response=payload)
        req = fynzah_requisite_for_payin(pay_in)
        self.assertEqual(req["card_number"], "4400430012345678")
        self.assertEqual(req["phone"], "+77015550101")
        self.assertEqual(req["bank"], "Kaspi Bank")
        self.assertNotIn("payment_form_url", req)

    @override_settings(
        FYNZAH_API_TOKEN="token",
        FYNZAH_SECRET="shop-secret",
        FYNZAH_MERCHANT_ID="M_FYN",
        C2CKZT_NAME="C2CKZT",
    )
    def test_c2ckzt_without_a_card_is_rejected(self):
        from payments.fynzah_client import fynzah_create_payment

        class Response:
            status_code = 200

            def json(self):
                return {"status": True, "result": {"id": "kz2", "state": "created", "address": None, "card": None}, "url": PAGE}

        pay_in = SimpleNamespace(
            id="55555555-5555-5555-5555-555555555555",
            amount=Decimal("15000"),
            currency=SimpleNamespace(symbol="KZT"),
            payment_system=SimpleNamespace(name="C2CKZT", currency=SimpleNamespace(symbol="KZT")),
            client=SimpleNamespace(client_id="player-kzt", phone="", email=""),
            order=None,
        )
        with patch("payments.fynzah_client.requests.post", return_value=Response()):
            self.assertIsNone(fynzah_create_payment(pay_in))


class FynzahC2ckztCascadePoolTests(TestCase):
    def test_c2ckzt_group_appears_in_the_pool_without_taking_a_slot(self):
        from basics.models import Balance, Currency, PaymentDetailsGroup, PaymentSystem, Trader
        from payments.cascade_board import board
        from payments.models import RoutingCascade, RoutingCascadeSlot

        kzt = Currency.objects.create(name="Tenge", symbol="KZT")
        ps = PaymentSystem.objects.create(
            name="C2CKZT",
            currency=kzt,
            required_fields={},
            usdt_exchange_rate=Decimal("525"),
            in_on=True,
        )
        gipay_user = User.objects.create_user("gipay1", "x")
        gipay = Trader.objects.create(
            user=gipay_user,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("50000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            currency=kzt,
            blocked=False,
        )
        PaymentDetailsGroup.objects.create(
            owner="gipay1",
            trader=gipay,
            currency=kzt,
            payment_system=ps,
            status=1,
            in_active=True,
            work_type="by_card",
            amount=Decimal("9999999"),
            limit_per_period=Decimal("50000000"),
        )
        cascade = RoutingCascade.objects.create(payment_system=ps, merchant=None)
        RoutingCascadeSlot.objects.create(cascade=cascade, trader=gipay, position=1)

        fynzah_user = User.objects.create_user("fynzah", "x")
        fynzah = Trader.objects.create(
            user=fynzah_user,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("50000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            currency=kzt,
            blocked=False,
        )
        PaymentDetailsGroup.objects.create(
            owner="Fynzah C2CKZT",
            trader=fynzah,
            currency=kzt,
            payment_system=ps,
            status=1,
            in_active=True,
            work_type="by_card",
            amount=Decimal("9999999"),
            limit_per_period=Decimal("50000000"),
        )

        payload = board(ps_id=str(ps.id), currency="KZT")
        self.assertEqual([row["username"] for row in payload["slots"]], ["gipay1"])
        self.assertIn("fynzah", [row["username"] for row in payload["pool"]])
        self.assertEqual(
            list(cascade.slots.order_by("position").values_list("trader__user__username", flat=True)),
            ["gipay1"],
        )
