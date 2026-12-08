from decimal import Decimal
from unittest.mock import patch
import inspect

from django.test import SimpleTestCase, override_settings

from types import SimpleNamespace

from payments.patriotpay_client import (
    _api_key,
    _secret_key,
    _sign_request,
    patriotpay_callback_url,
    patriotpay_create_invoice,
    patriotpay_map_requisite,
    patriotpay_payment_option_for,
    patriotpay_webhook_outcome,
    patriotpay_webhook_paid_amount,
    patriotpay_success_webhook_allows_completed_recalc,
    verify_webhook_token,
)
from payments.patriotpay_views import PatriotpayWebhookView
from payments.psp_payin import parse_psp_webhook_paid_amount, psp_success_webhook_allows_completed_recalc


class PatriotpayPayinHelpersTest(SimpleTestCase):
    @override_settings(
        PATRIOTPAY_PAYIN_OPTION="CROSS_BORDER",
        PATRIOTPAY_PAYIN_OPTION_MAP='{"C2CKZT":"CROSS_BORDER","C2C":"CROSS_BORDER"}',
    )
    def test_option_is_cross_border_for_c2ckzt(self):
        self.assertEqual(patriotpay_payment_option_for("C2CKZT"), "CROSS_BORDER")
        self.assertEqual(patriotpay_payment_option_for("C2C"), "CROSS_BORDER")

    def test_local_trader_uses_card_and_phone_on_patriot(self):
        local = SimpleNamespace(user=SimpleNamespace(username="patriot_local_kzt"))
        self.assertEqual(patriotpay_payment_option_for("C2C", local), "TO_CARD")
        self.assertEqual(patriotpay_payment_option_for("PHONEKZT", local), "TO_PHONE_NUMBER")
        self.assertEqual(patriotpay_payment_option_for("C2CKZT", local), "TO_CARD")

    def test_kgs_trader_uses_card_phone_and_qr(self):
        kgs = SimpleNamespace(user=SimpleNamespace(username="patriot_local_kgs"))
        self.assertEqual(patriotpay_payment_option_for("C2CKGS", kgs), "TO_CARD")
        self.assertEqual(patriotpay_payment_option_for("PHONEKGS", kgs), "TO_PHONE_NUMBER")
        self.assertEqual(patriotpay_payment_option_for("QRKGS", kgs), "QR")

    @override_settings(
        PATRIOTPAY_API_KEY="transgran-key",
        PATRIOTPAY_SECRET_KEY="transgran-secret",
        PATRIOTPAY_LOCAL_API_KEY="local-key",
        PATRIOTPAY_LOCAL_SECRET_KEY="local-secret",
    )
    def test_local_shop_keeps_its_own_keys(self):
        self.assertEqual(_api_key("local"), "local-key")
        self.assertEqual(_secret_key("local"), "local-secret")
        self.assertEqual(_api_key("main"), "transgran-key")
        local_sign = _sign_request(method="POST", url="https://api.patriotpay.club/x", body="{}", cabinet="local")
        main_sign = _sign_request(method="POST", url="https://api.patriotpay.club/x", body="{}", cabinet="main")
        self.assertNotEqual(local_sign, main_sign)

    @override_settings(
        PATRIOTPAY_API_KEY="transgran-key",
        PATRIOTPAY_SECRET_KEY="transgran-secret",
        PATRIOTPAY_LOCAL_API_KEY="",
        PATRIOTPAY_LOCAL_SECRET_KEY="",
    )
    def test_local_shop_does_not_borrow_transgran_keys(self):
        self.assertEqual(_api_key("local"), "")
        self.assertEqual(_secret_key("local"), "")

    @override_settings(
        PATRIOTPAY_API_KEY="transgran-key",
        PATRIOTPAY_LOCAL_API_KEY="kzt-key",
        PATRIOTPAY_LOCAL_SECRET_KEY="kzt-secret",
        PATRIOTPAY_KGS_API_KEY="kgs-key",
        PATRIOTPAY_KGS_SECRET_KEY="kgs-secret",
    )
    def test_kgs_shop_does_not_borrow_other_keys(self):
        self.assertEqual(_api_key("kgs"), "kgs-key")
        self.assertEqual(_secret_key("kgs"), "kgs-secret")
        self.assertEqual(_api_key("local"), "kzt-key")
        self.assertEqual(_api_key("main"), "transgran-key")

    def test_paid_is_success(self):
        self.assertEqual(patriotpay_webhook_outcome({"status": "paid"}), "success")
        self.assertEqual(patriotpay_webhook_outcome({"invoice": {"status": "paid"}}), "success")

    def test_expired_is_fail(self):
        self.assertEqual(patriotpay_webhook_outcome({"status": "expired"}), "fail")
        self.assertEqual(patriotpay_webhook_outcome({"status": "canceled"}), "fail")

    def test_new_is_ignored(self):
        self.assertIsNone(patriotpay_webhook_outcome({"status": "new"}))

    def test_paid_amount_from_sum(self):
        body = {
            "invoice": {
                "id": "inv-1",
                "internalId": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                "status": "paid",
                "sum": {"amount": "5004.50", "currency": "KZT", "subunit": 2},
            }
        }
        self.assertEqual(patriotpay_webhook_paid_amount(body), Decimal("5004.50"))
        self.assertTrue(patriotpay_success_webhook_allows_completed_recalc(body))
        self.assertEqual(parse_psp_webhook_paid_amount(body), Decimal("5004.50"))
        self.assertTrue(psp_success_webhook_allows_completed_recalc(body))

    def test_paid_amount_skips_usdt_sum_uses_kzt(self):
        body = {
            "invoice": {
                "id": "inv-1",
                "internalId": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                "status": "paid",
                "amount": "5000.00",
                "currency": "KZT",
                "sum": {"amount": "10.62789610", "currency": "USDT"},
            }
        }
        self.assertEqual(patriotpay_webhook_paid_amount(body), Decimal("5000.00"))
        self.assertEqual(parse_psp_webhook_paid_amount(body), Decimal("5000.00"))

    def test_paid_amount_prefers_sum_over_invoice_amount(self):
        body = {
            "invoice": {
                "id": "inv-1",
                "internalId": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                "status": "recalculated",
                "amount": "5000.00",
                "sum": {"amount": "5004.50", "currency": "KZT", "subunit": 2},
            }
        }
        self.assertEqual(patriotpay_webhook_paid_amount(body), Decimal("5004.50"))
        self.assertEqual(parse_psp_webhook_paid_amount(body), Decimal("5004.50"))
        self.assertTrue(psp_success_webhook_allows_completed_recalc(body))

    def test_paid_amount_uses_deal_payment_taker_sum_over_invoice_sum(self):
        """Регресс: invoice.sum (запрос) не должен перекрывать deal.payment.takerSum."""
        body = {
            "invoice": {
                "id": "inv-1",
                "internalId": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                "status": "paid",
                "sum": {"amount": "6000.00", "currency": "KZT"},
                "deal": {
                    "id": "deal-1",
                    "payment": {
                        "takerSum": {"amount": "6100.50", "currency": "KZT"},
                    },
                },
            }
        }
        self.assertEqual(patriotpay_webhook_paid_amount(body), Decimal("6100.50"))
        self.assertEqual(parse_psp_webhook_paid_amount(body), Decimal("6100.50"))

    def test_paid_amount_prefers_received_sum_from_taker_over_invoice_sum(self):
        """Prod PatriotPay: invoice.sum остаётся запрошенной, факт в receivedSumFromTaker."""
        body = {
            "invoice": {
                "id": "dbab01e5-bfc6-4788-b4d4-7a181f6c33dc",
                "internalId": "80b212af-9308-422b-a313-b478b31bf981",
                "status": "paid",
                "sum": {"amount": "6000.00", "subunit": 2, "currency": "KZT"},
                "receivedSumFromTaker": {
                    "amount": "8001.24",
                    "subunit": 2,
                    "currency": "KZT",
                },
                "receivedSumFromMaker": {
                    "amount": "17.12007872",
                    "subunit": 8,
                    "currency": "USDT",
                },
                "deal": {
                    "id": "dbab01e5-bfc6-4788-b4d4-7a181f6c33dc",
                    "status": "completed",
                    "disputeResult": "AMOUNT_CHANGED",
                    "disputeReasonData": {"amount": "8001.24"},
                    "payment": {
                        "takerSum": {
                            "amount": "8001.24",
                            "subunit": 2,
                            "currency": "KZT",
                        }
                    },
                },
            },
            "notificationType": "invoice",
        }
        self.assertEqual(patriotpay_webhook_paid_amount(body), Decimal("8001.24"))
        self.assertEqual(parse_psp_webhook_paid_amount(body), Decimal("8001.24"))
        self.assertTrue(psp_success_webhook_allows_completed_recalc(body))

    def test_view_does_not_skip_completed_success(self):
        src = inspect.getsource(PatriotpayWebhookView._handle_success)
        self.assertIn("handle_psp_success_webhook", src)
        self.assertNotIn('name == "Completed"', src)

    def test_map_card_requisite(self):
        req = patriotpay_map_requisite(
            {
                "deals": [
                    {
                        "paymentMethod": "kaspi",
                        "paymentOption": "TO_CARD",
                        "requisites": {"requisites": "4400 4301 8283 9016", "holder": "IVAN"},
                    }
                ]
            }
        )
        self.assertEqual(req["card_number"], "4400430182839016")
        self.assertEqual(req["owner"], "IVAN")
        self.assertEqual(req["bank"], "kaspi")

    def test_map_phone_requisite(self):
        req = patriotpay_map_requisite(
            {
                "deals": [
                    {
                        "paymentMethod": "kaspi",
                        "paymentOption": "TO_PHONE_NUMBER",
                        "requisites": {"requisites": "77001234567", "holder": "IVAN"},
                    }
                ]
            }
        )
        self.assertEqual(req["phone"], "+77001234567")

    @override_settings(
        PATRIOTPAY_API_BASE="https://api.patriotpay.club",
        PATRIOTPAY_API_KEY="api-key",
        PATRIOTPAY_SECRET_KEY="secret",
        PATRIOTPAY_PAYIN_OPTION="CROSS_BORDER",
    )
    @patch(
        "payments.patriotpay_client._request",
        return_value=(True, {"id": "inv-1", "deals": [{"id": "deal-1"}]}),
    )
    def test_create_sends_cross_border_kzt_tjs(self, req):
        ok, data = patriotpay_create_invoice(
            amount=Decimal("20000"),
            internal_id="po-1",
            currency="KZT",
            notification_url="https://api.avapay.net/api/v1/webhooks/psp/patriotpay/",
            notification_token="tok",
            payment_option="CROSS_BORDER",
            cross_border_currency="TJS",
            cross_border_requisite_type="CARD",
        )
        self.assertTrue(ok)
        payload = req.call_args.kwargs["json_payload"]
        self.assertEqual(payload["type"], "in")
        self.assertEqual(payload["currency"], "KZT")
        self.assertEqual(payload["amount"], "20000")
        self.assertEqual(payload["paymentOption"], "CROSS_BORDER")
        self.assertEqual(payload["crossBorderRequisiteType"], "CARD")
        self.assertNotIn("crossBorderCurrency", payload)
        self.assertTrue(payload["startDeal"])
        self.assertEqual(req.call_args.args[:2], ("POST", "/api/merchant/invoices"))

    @override_settings(PUBLIC_API_URL="https://api.avapay.net")
    def test_callback_url(self):
        self.assertEqual(patriotpay_callback_url(), "https://api.avapay.net/api/v1/webhooks/psp/patriotpay/")

    @override_settings(PATRIOTPAY_SECRET_KEY="secret", PATRIOTPAY_WEBHOOK_SKIP_VERIFY=False)
    def test_webhook_token(self):
        self.assertTrue(verify_webhook_token("abc", "abc"))
        self.assertFalse(verify_webhook_token("abc", "xyz"))
        self.assertFalse(verify_webhook_token("", "abc"))

    @override_settings(PATRIOTPAY_SECRET_KEY="secret")
    def test_hmac_sha1_signature(self):
        import base64
        import hashlib
        import hmac

        body = '{"amount":"1000"}'
        url = "https://api.patriotpay.club/api/merchant/invoices"
        expected = base64.b64encode(
            hmac.new(b"secret", f"POST{url}{body}".encode("utf-8"), hashlib.sha1).digest()
        ).decode("ascii")
        self.assertEqual(_sign_request(method="POST", url=url, body=body), expected)
