import hashlib
import hmac
import json

from django.test import SimpleTestCase, override_settings

from payments.pipay_client import (
    pipay_map_requisite,
    pipay_method_for,
    pipay_sign,
    pipay_signature_ok,
    pipay_webhook_outcome,
)


class PipayMappingTests(SimpleTestCase):
    def test_bank_and_geo_pick_method(self):
        self.assertEqual(pipay_method_for("MTS", "BRL"), ("m2cbrl", "mts"))
        self.assertEqual(pipay_method_for("VTB", "BRL"), ("m2vbrl", "vtb"))
        self.assertEqual(pipay_method_for("SberBank", "BRL"), ("m2cbrl", "sber"))
        self.assertEqual(pipay_method_for("TBank", "UZS"), ("m2tbank", "tbank"))
        self.assertEqual(pipay_method_for("Ozon", "TJS"), ("m2ontjs", "ozon"))
        self.assertEqual(pipay_method_for("Ozon", "UZS"), ("m2onuzs", "ozon"))
        self.assertEqual(pipay_method_for("Ozon", "VND"), ("ozonsbp", "ozon"))
        self.assertIsNone(pipay_method_for("TBank", "TJS"))
        self.assertIsNone(pipay_method_for("SberBank", "UZS"))

    @override_settings(PIPAY_METHOD_MAP='{"SBER:UZS":"m2sber"}')
    def test_env_map_overrides_geo(self):
        self.assertEqual(pipay_method_for("SberBank", "UZS")[0], "m2sber")

    def test_page_and_phone(self):
        req = pipay_map_requisite(
            {
                "status": True,
                "result": {
                    "address": "+992900000000",
                    "recipient": "HOLDER",
                    "bankName": "Bank",
                },
                "url": "https://checkout.com/66dc4b308b78c",
            }
        )
        self.assertEqual(req["phone"], "+992900000000")
        self.assertEqual(req["owner"], "HOLDER")
        self.assertEqual(req["bank"], "Bank")
        self.assertEqual(req["payment_form_url"], "https://checkout.com/66dc4b308b78c")

    def test_card_address(self):
        req = pipay_map_requisite({"result": {"address": "4111111111111111", "recipient": "A"}})
        self.assertEqual(req["card_number"], "4111111111111111")

    def test_webhook_states(self):
        self.assertEqual(pipay_webhook_outcome({"state": "finished"}), "success")
        self.assertEqual(pipay_webhook_outcome({"result": {"state": "expired"}}), "fail")
        self.assertIsNone(pipay_webhook_outcome({"state": "pending"}))

    @override_settings(PIPAY_SECRET="shop-secret")
    def test_signature_matches_raw_body(self):
        body = json.dumps({"orderId": "1", "state": "finished"}, separators=(",", ":"))
        sign = hmac.new(b"shop-secret", body.encode(), hashlib.sha256).hexdigest()
        self.assertEqual(sign, pipay_sign(body, "shop-secret"))
        self.assertTrue(pipay_signature_ok(body.encode(), sign))
        self.assertFalse(pipay_signature_ok(body.encode(), "nope"))
