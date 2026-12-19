"""Fynzah NSPK link selection, signature and the 1xbet deposit field."""
import hashlib
import hmac
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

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
    def test_deposit_returns_external_link(self):
        pay_in = SimpleNamespace(id="11111111-1111-1111-1111-111111111111", payment_system=SimpleNamespace(name="NSPKQR"))
        with patch("payments.integrations.melbet.services.generate_link", return_value="https://pay.avapay.net/11111111-1111-1111-1111-111111111111"), patch(
            "payments.psp_payin.requisite_for_payin",
            return_value={"payment_form_url": NSPK},
        ):
            body = deposit_response(pay_in)
        self.assertEqual(body["redirect_url"], "https://pay.avapay.net/11111111-1111-1111-1111-111111111111")
        self.assertEqual(body["destination_account_number"], NSPK)

    def test_deposit_skips_link_that_is_our_page(self):
        page = "https://pay.avapay.net/22222222-2222-2222-2222-222222222222"
        pay_in = SimpleNamespace(id="22222222-2222-2222-2222-222222222222", payment_system=SimpleNamespace(name="TBank"))
        with patch("payments.integrations.melbet.services.generate_link", return_value=page), patch(
            "payments.psp_payin.requisite_for_payin",
            return_value={"payment_form_url": page + "/"},
        ):
            body = deposit_response(pay_in)
        self.assertNotIn("destination_account_number", body)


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
