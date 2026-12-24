import hashlib
import hmac
import json
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.urls import Resolver404, resolve
from rest_framework.test import APIClient

from basics.models import Balance, Language
from merchant.models import Merchant
from payments.integrations.express.models import ExpressIntegrationConfig, ExpressMethod
from payments.integrations.express.signing import dumps_body, sign_webhook


class ExpressRoutesLeaveOtherApisTest(SimpleTestCase):
    def test_existing_routes_still_resolve(self):
        expected = {
            "/api/v1/payments/balance/": "payments:merchant-balance",
            "/api/v1/integrations/melbet/deposit/": "melbet:deposit",
            "/api/v1/integrations/1xbet/deposit/": "onexbet:deposit",
            "/api/v1/webhooks/psp/fynzah/": "webhook-fynzah",
            "/api/v1/bot/check_user/": "bots:bots.views.check_user",
            "/api/v1/payment_settings/": "express:payment-settings",
            "/api/v1/exchange/": "express:exchange",
            "/api/v1/balance/": "express:balance",
        }
        for path, name in expected.items():
            self.assertEqual(resolve(path).view_name, name, path)

    def test_unknown_api_path_is_not_captured_by_express(self):
        with self.assertRaises(Resolver404):
            resolve("/api/v1/payments/does-not-exist/")


class ExpressSignTest(TestCase):
    def test_worked_example(self):
        payload = {
            "id": "0f3c5e7a9b1d2f4a6c8e0b2d4f6a8c0e",
            "event": "status_changed",
            "status": "success",
        }
        url = "https://example.net/callback/sx/1a2b3c4d-5e6f-4a1b-8c2d-3e4f5a6b7c8d/"
        body, digest = sign_webhook(payload, url, "example-secret-123")
        self.assertEqual(
            body,
            '{"id": "0f3c5e7a9b1d2f4a6c8e0b2d4f6a8c0e", "event": "status_changed", "status": "success"}',
        )
        self.assertEqual(digest, "2eeebf606242f15c502948b60bb8a3af0a444b664ee34ac21a93565b6140cf76")
        self.assertEqual(body, dumps_body(payload))


class ExpressApiTest(TestCase):
    def setUp(self):
        language, _ = Language.objects.get_or_create(name="English")
        user = User.objects.create(username="express-test")
        balance = Balance.objects.create(type=0, amount=Decimal("123.45"))
        frozen = Balance.objects.create(type=1, amount=Decimal("0"))
        merchant = Merchant.objects.create(
            user=user,
            language=language,
            balance=balance,
            frozen_balance=frozen,
        )
        self.config = ExpressIntegrationConfig.objects.create(
            merchant=merchant,
            bearer_token="bearer-test-token",
            webhook_secret="example-secret-123",
            active=True,
        )
        ExpressMethod.objects.create(
            config=self.config,
            code="rub-sbp",
            currency="RUB",
            min_amount=Decimal("1000"),
            max_amount=Decimal("150000"),
            total_fee=Decimal("10"),
            usdt_rate=Decimal("100"),
            kind=ExpressMethod.KIND_SBP,
            active=True,
        )
        ExpressMethod.objects.create(
            config=self.config,
            code="rub-ozon",
            currency="RUB",
            min_amount=Decimal("100"),
            max_amount=Decimal("150000"),
            total_fee=Decimal("13"),
            usdt_rate=Decimal("100"),
            kind=ExpressMethod.KIND_TRANSGRAN,
            payment_system_name="Ozon",
            cross_border_currency="UZS",
            active=True,
        )
        ExpressMethod.objects.create(
            config=self.config,
            code="rub-tbank",
            currency="RUB",
            min_amount=Decimal("100"),
            max_amount=Decimal("150000"),
            total_fee=Decimal("11.5"),
            usdt_rate=Decimal("100"),
            kind=ExpressMethod.KIND_TRANSGRAN,
            payment_system_name="TBank",
            cross_border_currency="UZS",
            active=True,
        )
        ExpressMethod.objects.create(
            config=self.config,
            code="rub-psb",
            currency="RUB",
            min_amount=Decimal("100"),
            max_amount=Decimal("150000"),
            total_fee=Decimal("9"),
            usdt_rate=Decimal("100"),
            kind=ExpressMethod.KIND_TRANSGRAN,
            payment_system_name="PSB",
            cross_border_currency="TJS",
            active=True,
        )
        ExpressMethod.objects.create(
            config=self.config,
            code="rub-uralsib",
            currency="RUB",
            min_amount=Decimal("100"),
            max_amount=Decimal("150000"),
            total_fee=Decimal("9"),
            usdt_rate=Decimal("100"),
            kind=ExpressMethod.KIND_TRANSGRAN,
            payment_system_name="Uralsib",
            cross_border_currency="TJS",
            active=True,
        )
        ExpressMethod.objects.create(
            config=self.config,
            code="rub-gazprom",
            currency="RUB",
            min_amount=Decimal("100"),
            max_amount=Decimal("150000"),
            total_fee=Decimal("9"),
            usdt_rate=Decimal("100"),
            kind=ExpressMethod.KIND_TRANSGRAN,
            payment_system_name="Gazprombank",
            cross_border_currency="TJS",
            active=True,
        )
        ExpressMethod.objects.create(
            config=self.config,
            code="kzt-c2c",
            currency="KZT",
            min_amount=Decimal("20000"),
            max_amount=Decimal("500000"),
            total_fee=Decimal("14"),
            usdt_rate=Decimal("500"),
            kind=ExpressMethod.KIND_CARD,
            payment_system_name="C2C",
            active=True,
        )
        ExpressMethod.objects.create(
            config=self.config,
            code="kzt-c2ckzt",
            currency="KZT",
            min_amount=Decimal("3000"),
            max_amount=Decimal("500000"),
            total_fee=Decimal("12"),
            usdt_rate=Decimal("500"),
            kind=ExpressMethod.KIND_TRANSGRAN,
            payment_system_name="C2CKZT",
            active=True,
        )
        ExpressMethod.objects.create(
            config=self.config,
            code="kzt-phonekzt",
            currency="KZT",
            min_amount=Decimal("20000"),
            max_amount=Decimal("500000"),
            total_fee=Decimal("14"),
            usdt_rate=Decimal("500"),
            kind=ExpressMethod.KIND_SBP,
            payment_system_name="PHONEKZT",
            active=True,
        )
        self.client = APIClient()
        self.headers = {"HTTP_AUTHORIZATION": "Bearer bearer-test-token"}

    def test_settings_and_balance(self):
        settings = self.client.get("/api/v1/payment_settings/", **self.headers)
        self.assertEqual(settings.status_code, 200)
        codes = {row["payment_settings"]: row for row in settings.json()}
        self.assertIn("rub-sbp", codes)
        self.assertIn("rub-ozon", codes)
        self.assertIn("rub-tbank", codes)
        self.assertIn("rub-psb", codes)
        self.assertIn("rub-uralsib", codes)
        self.assertIn("rub-gazprom", codes)
        self.assertIn("kzt-c2c", codes)
        self.assertIn("kzt-c2ckzt", codes)
        self.assertIn("kzt-phonekzt", codes)
        self.assertEqual(codes["rub-sbp"]["currency"], "RUB")
        self.assertEqual(codes["kzt-c2ckzt"]["currency"], "KZT")
        self.assertEqual(codes["kzt-phonekzt"]["currency"], "KZT")
        self.assertEqual(codes["rub-uralsib"]["total_fee"], "9")
        self.assertEqual(codes["rub-uralsib"]["min_amount"], "100")
        self.assertEqual(codes["rub-gazprom"]["total_fee"], "9")
        self.assertEqual(codes["rub-gazprom"]["min_amount"], "100")
        self.assertEqual(codes["kzt-c2c"]["total_fee"], "14")
        self.assertEqual(codes["kzt-c2c"]["min_amount"], "20000")
        self.assertEqual(codes["kzt-phonekzt"]["total_fee"], "14")
        self.assertEqual(codes["kzt-phonekzt"]["min_amount"], "20000")
        self.assertEqual(codes["kzt-c2ckzt"]["total_fee"], "12")
        self.assertEqual(codes["kzt-c2ckzt"]["min_amount"], "3000")
        self.assertEqual(codes["rub-sbp"]["total_fee"], "10")
        self.assertFalse(codes["rub-sbp"]["receipt_required"])
        self.assertEqual(codes["rub-ozon"]["total_fee"], "13")
        self.assertEqual(codes["rub-ozon"]["min_amount"], "100")
        self.assertEqual(codes["rub-tbank"]["total_fee"], "11.5")
        self.assertEqual(codes["rub-tbank"]["min_amount"], "100")
        self.assertEqual(codes["rub-psb"]["total_fee"], "9")
        self.assertEqual(codes["rub-psb"]["min_amount"], "100")
        balance = self.client.get("/api/v1/balance/", **self.headers)
        self.assertEqual(balance.json()["available_balance"], "123.45")
        denied = self.client.get("/api/v1/balance/")
        self.assertEqual(denied.status_code, 401)
        self.assertEqual(denied.json()["result"], "error")

    @patch("payments.integrations.express.callbacks.send_order_webhook")
    def test_ozon_and_tbank_test_orders_go_to_pipay_geos(self, _webhook):
        ozon_id = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        tbank_id = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        ozon = self.client.post(
            "/api/v1/exchange/",
            {
                "id": ozon_id,
                "payment_settings": "rub-ozon",
                "needed_amount": "5000",
                "webhook": "https://1241arsasd.bid/callback/sx/ae7adaf8-a54d-4873-9198-2618b82eb799/",
                "test": True,
            },
            format="json",
            **self.headers,
        )
        tbank = self.client.post(
            "/api/v1/exchange/",
            {
                "id": tbank_id,
                "payment_settings": "rub-tbank",
                "needed_amount": "7000",
                "webhook": "https://1241arsasd.bid/callback/sx/ae7adaf8-a54d-4873-9198-2618b82eb799/",
                "test": True,
            },
            format="json",
            **self.headers,
        )
        self.assertEqual(ozon.status_code, 200)
        self.assertEqual(ozon.json()["status"], "payment_wait")
        self.assertEqual(ozon.json()["bank_name"], "Ozon")
        self.assertEqual(ozon.json()["recipient_country"], "Uzbekistan")
        self.assertTrue(ozon.json()["credentials"].startswith("+99890"))
        self.assertTrue(ozon.json()["credentials"][1:].isdigit())
        self.assertEqual(len(ozon.json()["credentials"]), 13)
        self.assertEqual(tbank.status_code, 200)
        self.assertEqual(tbank.json()["bank_name"], "TBank")
        self.assertEqual(tbank.json()["recipient_country"], "Uzbekistan")
        self.assertTrue(tbank.json()["credentials"].startswith("+99890"))
        self.assertTrue(tbank.json()["credentials"][1:].isdigit())
        self.assertEqual(len(tbank.json()["credentials"]), 13)

        from payments.integrations.express.models import ExpressMethod
        from payments.integrations.express.services import recipient_country_for
        from payments.pipay_client import pipay_method_for

        ozon_method = ExpressMethod.objects.get(config=self.config, code="rub-ozon")
        tbank_method = ExpressMethod.objects.get(config=self.config, code="rub-tbank")
        self.assertEqual(pipay_method_for(ozon_method.payment_system_name, ozon_method.cross_border_currency), ("m2onuzs", "ozon"))
        self.assertEqual(pipay_method_for(tbank_method.payment_system_name, tbank_method.cross_border_currency), ("m2tbank", "tbank"))
        self.assertEqual(recipient_country_for(ozon_method), "Uzbekistan")
        self.assertEqual(recipient_country_for(tbank_method), "Uzbekistan")

    @patch("payments.integrations.express.callbacks.send_order_webhook")
    def test_tbank_hex_order_keeps_same_credentials_on_get_and_cancel(self, _webhook):
        import phonenumbers

        order_id = "6d9a0c9ce8aa2f6df36f296cdc3c4bf8"
        created = self.client.post(
            "/api/v1/exchange/",
            {
                "id": order_id,
                "payment_settings": "rub-tbank",
                "needed_amount": "1000",
                "webhook": "https://1241arsasd.bid/callback/sx/ae7adaf8-a54d-4873-9198-2618b82eb799/",
                "test": True,
            },
            format="json",
            **self.headers,
        )
        self.assertEqual(created.status_code, 200)
        body = created.json()
        self.assertEqual(body["id"], order_id)
        self.assertEqual(body["payment_amount"], "1000")
        self.assertTrue(body["credentials"].startswith("+99890"))
        self.assertTrue(body["credentials"][1:].isdigit())
        parsed = phonenumbers.parse(body["credentials"], None)
        self.assertTrue(phonenumbers.is_valid_number(parsed), body["credentials"])
        fetched = self.client.get(f"/api/v1/exchange/{order_id}/", **self.headers)
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json()["id"], order_id)
        self.assertEqual(fetched.json()["credentials"], body["credentials"])
        self.assertEqual(fetched.json()["payment_amount"], body["payment_amount"])
        canceled = self.client.post(f"/api/v1/exchange/{order_id}/cancel/", {}, format="json", **self.headers)
        self.assertEqual(canceled.status_code, 200)
        self.assertEqual(canceled.json()["id"], order_id)
        self.assertEqual(canceled.json()["status"], "canceled")
        self.assertEqual(canceled.json()["credentials"], body["credentials"])
        self.assertEqual(canceled.json()["payment_amount"], body["payment_amount"])

    @patch("payments.integrations.express.callbacks.send_order_webhook")
    def test_psb_test_order_is_tajikistan_transgran(self, _webhook):
        order_id = "cccccccccccccccccccccccccccccccc"
        created = self.client.post(
            "/api/v1/exchange/",
            {
                "id": order_id,
                "payment_settings": "rub-psb",
                "needed_amount": "5000",
                "webhook": "https://1241arsasd.bid/callback/sx/ae7adaf8-a54d-4873-9198-2618b82eb799/",
                "test": True,
            },
            format="json",
            **self.headers,
        )
        self.assertEqual(created.status_code, 200)
        body = created.json()
        self.assertEqual(body["status"], "payment_wait")
        self.assertEqual(body["bank_name"], "PSB")
        self.assertEqual(body["recipient_country"], "Tajikistan")
        self.assertTrue(body["credentials"].startswith("+99290"))
        self.assertTrue(body["credentials"][1:].isdigit())
        self.assertEqual(len(body["credentials"]), 13)

        from payments.integrations.express.models import ExpressMethod
        from payments.integrations.express.services import recipient_country_for
        from trade.routing.ps_names import transgran_ps_names

        method = ExpressMethod.objects.get(config=self.config, code="rub-psb")
        self.assertEqual(method.payment_system_name, "PSB")
        self.assertEqual(method.cross_border_currency, "TJS")
        self.assertEqual(recipient_country_for(method), "Tajikistan")
        self.assertIn("PSB", transgran_ps_names())

    @patch("payments.integrations.express.callbacks.send_order_webhook")
    def test_uralsib_and_gazprom_test_orders_are_tajikistan_transgran(self, _webhook):
        import phonenumbers

        for code, bank, order_id in (
            ("rub-uralsib", "Uralsib", "dddddddddddddddddddddddddddddddd"),
            ("rub-gazprom", "Gazprombank", "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"),
        ):
            created = self.client.post(
                "/api/v1/exchange/",
                {
                    "id": order_id,
                    "payment_settings": code,
                    "needed_amount": "5000",
                    "webhook": "https://1241arsasd.bid/callback/sx/ae7adaf8-a54d-4873-9198-2618b82eb799/",
                    "test": True,
                },
                format="json",
                **self.headers,
            )
            self.assertEqual(created.status_code, 200, created.content)
            body = created.json()
            self.assertEqual(body["status"], "payment_wait")
            self.assertEqual(body["bank_name"], bank)
            self.assertEqual(body["recipient_country"], "Tajikistan")
            self.assertTrue(body["credentials"].startswith("+99290"), body["credentials"])
            self.assertTrue(body["credentials"][1:].isdigit())
            parsed = phonenumbers.parse(body["credentials"], None)
            self.assertTrue(phonenumbers.is_valid_number(parsed), body["credentials"])
            method = ExpressMethod.objects.get(config=self.config, code=code)
            self.assertEqual(method.cross_border_currency, "TJS")

    @patch("payments.integrations.express.callbacks.send_order_webhook")
    def test_kzt_test_orders_return_card_or_phone(self, _webhook):
        import phonenumbers

        card = self.client.post(
            "/api/v1/exchange/",
            {
                "id": "11111111111111111111111111111111",
                "payment_settings": "kzt-c2ckzt",
                "needed_amount": "5000",
                "webhook": "https://1241arsasd.bid/callback/sx/ae7adaf8-a54d-4873-9198-2618b82eb799/",
                "test": True,
            },
            format="json",
            **self.headers,
        )
        local = self.client.post(
            "/api/v1/exchange/",
            {
                "id": "22222222222222222222222222222222",
                "payment_settings": "kzt-c2c",
                "needed_amount": "20000",
                "webhook": "https://1241arsasd.bid/callback/sx/ae7adaf8-a54d-4873-9198-2618b82eb799/",
                "test": True,
            },
            format="json",
            **self.headers,
        )
        phone = self.client.post(
            "/api/v1/exchange/",
            {
                "id": "33333333333333333333333333333333",
                "payment_settings": "kzt-phonekzt",
                "needed_amount": "20000",
                "webhook": "https://1241arsasd.bid/callback/sx/ae7adaf8-a54d-4873-9198-2618b82eb799/",
                "test": True,
            },
            format="json",
            **self.headers,
        )
        self.assertEqual(card.status_code, 200, card.content)
        self.assertEqual(local.status_code, 200, local.content)
        self.assertEqual(phone.status_code, 200, phone.content)
        self.assertTrue(card.json()["credentials"].isdigit())
        self.assertEqual(len(card.json()["credentials"]), 16)
        self.assertTrue(card.json()["credentials"].startswith("4400"))
        self.assertEqual(card.json()["bank_name"], "Kaspi Bank")
        self.assertEqual(card.json()["recipient_name"], "Test Recipient")
        self.assertEqual(card.json()["recipient_country"], "Kazakhstan")
        fetched_card = self.client.get("/api/v1/exchange/11111111111111111111111111111111/", **self.headers)
        self.assertEqual(fetched_card.json()["credentials"], card.json()["credentials"])
        self.assertEqual(fetched_card.json()["bank_name"], card.json()["bank_name"])
        self.assertEqual(fetched_card.json()["recipient_country"], "Kazakhstan")
        self.assertEqual(fetched_card.json()["payment_amount"], "5000")
        self.assertTrue(local.json()["credentials"].startswith("4400"))
        self.assertNotIn("recipient_country", local.json())
        self.assertEqual(phone.json()["payment_amount"], "20000")
        self.assertTrue(phone.json()["credentials"].startswith("+7701"))
        self.assertEqual(phone.json()["bank_name"], "PHONEKZT")
        parsed = phonenumbers.parse(phone.json()["credentials"], None)
        self.assertTrue(phonenumbers.is_valid_number(parsed), phone.json()["credentials"])
        self.assertEqual(phonenumbers.region_code_for_number(parsed), "KZ")
        fetched = self.client.get("/api/v1/exchange/33333333333333333333333333333333/", **self.headers)
        self.assertEqual(fetched.json()["credentials"], phone.json()["credentials"])
        self.assertEqual(fetched.json()["payment_amount"], "20000")

    @patch("payments.integrations.express.callbacks.send_order_webhook")
    def test_test_order_is_idempotent_and_cancelable(self, _webhook):
        body = {
            "id": "0123456789abcdef0123456789abcdef",
            "payment_settings": "rub-sbp",
            "needed_amount": "5000",
            "user_uid": "9a1b2c3d4e5f60718293a4b5c6d7e8f9",
            "user_orders": 3,
            "webhook": "https://1241arsasd.bid/callback/sx/ae7adaf8-a54d-4873-9198-2618b82eb799/",
            "test": True,
        }
        first = self.client.post("/api/v1/exchange/", body, format="json", **self.headers)
        second = self.client.post("/api/v1/exchange/", body, format="json", **self.headers)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["id"], body["id"])
        self.assertEqual(first.json()["status"], "payment_wait")
        self.assertEqual(first.json()["payment_amount"], "5000")
        self.assertEqual(first.json()["credentials"], "+79990123456")
        self.assertTrue(first.json()["credentials"][1:].isdigit())
        self.assertEqual(first.json()["bank_name"], "Test Bank")
        self.assertEqual(first.json()["recipient_name"], "Test Recipient")
        self.assertEqual(second.json(), first.json())
        status = self.client.get(f"/api/v1/exchange/{body['id']}/", **self.headers)
        self.assertEqual(status.json()["status"], "payment_wait")
        canceled = self.client.post(f"/api/v1/exchange/{body['id']}/cancel/", {}, format="json", **self.headers)
        self.assertEqual(canceled.json()["status"], "canceled")
        again = self.client.post(f"/api/v1/exchange/{body['id']}/cancel/", {}, format="json", **self.headers)
        self.assertEqual(again.json()["status"], "canceled")

    @patch("payments.integrations.express.services.fetch_express_rub_rate", return_value=Decimal("100"))
    @patch("payments.integrations.express.callbacks.requests.post")
    def test_mark_paid_signs_like_python_dumps(self, post, _rate):
        post.return_value.status_code = 200
        post.return_value.text = "OK"
        from payments.integrations.express.services import get_order, mark_order_paid

        order_id = "abcdef0123456789abcdef0123456789"
        self.client.post(
            "/api/v1/exchange/",
            {
                "id": order_id,
                "payment_settings": "rub-sbp",
                "needed_amount": "5000",
                "webhook": "https://example.net/callback/sx/1a2b3c4d-5e6f-4a1b-8c2d-3e4f5a6b7c8d/",
                "test": True,
            },
            format="json",
            **self.headers,
        )
        mark_order_paid(get_order(self.config, order_id))
        sent = post.call_args
        raw = sent.kwargs["data"]
        payload = json.loads(raw)
        self.assertEqual(payload["status"], "success")
        self.assertEqual(payload["paid_amount"], "5000")
        self.assertEqual(payload["net_usdt"], "45")
        url = "https://example.net/callback/sx/1a2b3c4d-5e6f-4a1b-8c2d-3e4f5a6b7c8d/"
        expect = hmac.new(b"example-secret-123", raw + url.encode(), hashlib.sha256).hexdigest()
        self.assertEqual(sent.kwargs["headers"]["SIGN"], expect)
        got = self.client.get(f"/api/v1/exchange/{order_id}/", **self.headers)
        self.assertEqual(got.json()["net_usdt"], "45")

    def test_receipt_and_test_withdrawal(self):
        order_id = "fedcba9876543210fedcba9876543210"
        self.client.post(
            "/api/v1/exchange/",
            {
                "id": order_id,
                "payment_settings": "rub-sbp",
                "needed_amount": "1000",
                "webhook": "https://1241arsasd.bid/callback/sx/ae7adaf8-a54d-4873-9198-2618b82eb799/",
                "test": True,
            },
            format="json",
            **self.headers,
        )
        upload = SimpleUploadedFile("receipt.jpg", b"\xff\xd8\xff" + b"a" * 32, content_type="image/jpeg")
        saved = self.client.post(
            f"/api/v1/exchange/{order_id}/upload-receipt/",
            {"receipt_file": upload, "kind": "receipt"},
            **self.headers,
        )
        self.assertEqual(saved.status_code, 200)
        self.assertTrue(saved.json()["accepted"])
        wallet = "T" + "A" * 33
        request_id = "11111111111111111111111111111111"
        body = {"amount": "5", "wallet": wallet, "client_request_id": request_id, "test": True}
        first = self.client.post("/api/v1/balance/withdrawal/", body, format="json", **self.headers)
        second = self.client.post("/api/v1/balance/withdrawal/", body, format="json", **self.headers)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["status"], "pending")
        self.assertNotIn("txid", first.json())
        self.assertEqual(second.json()["id"], first.json()["id"])
        listed = self.client.get("/api/v1/balance/withdrawal/", **self.headers)
        self.assertEqual(len(listed.json()), 1)
        one = self.client.get(f"/api/v1/balance/withdrawal/?client_request_id={request_id}", **self.headers)
        self.assertEqual(one.json()["client_request_id"], request_id)

    @patch("payments.integrations.express.services.fetch_express_rub_rate", return_value=Decimal("87.40"))
    def test_psb_net_usdt_uses_abcex_rate(self, _rate):
        from payments.integrations.express.services import net_usdt_for

        method = ExpressMethod.objects.get(config=self.config, code="rub-psb")
        method.payment_system_name = "PSB"
        net = net_usdt_for(method, Decimal("1000"))
        self.assertEqual(net, Decimal("10.411899"))

    @patch("payments.integrations.express.services.fetch_express_kzt_rate", return_value=Decimal("481.81"))
    def test_kzt_net_usdt_ignores_marked_up_ps_rate(self, _rate):
        from basics.models import Currency, PaymentSystem
        from payments.integrations.express.services import net_usdt_for

        currency = Currency.objects.create(symbol="KZT", name="Tenge")
        PaymentSystem.objects.create(
            name="C2CKZT",
            currency=currency,
            required_fields={},
            usdt_exchange_rate=Decimal("487.42"),
        )
        method = ExpressMethod.objects.get(config=self.config, code="kzt-c2ckzt")
        net = net_usdt_for(method, Decimal("3000"))
        self.assertEqual(net, Decimal("5.479338"))
        local = ExpressMethod.objects.get(config=self.config, code="kzt-c2c")
        self.assertEqual(net_usdt_for(local, Decimal("20000")), Decimal("35.698719"))
