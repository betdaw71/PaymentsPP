"""Triada SBP_QR link selection, signature and 1xbet NSPK redirect."""
import base64
import hashlib
import hmac
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from payments.integrations.melbet.services import deposit_response
from payments.triada_client import (
    triada_map_requisite,
    triada_payment_link,
    triada_signature,
    triada_webhook_outcome,
)


NSPK = "https://qr.nspk.ru/AS100000000000000000000000000000"
PAGE = "https://pay.triada.example/invoice?id=inv-1"


def _invoice(**deal_extra):
    deal = {
        "id": "deal-1",
        "status": "transfer_waiting",
        "paymentMethod": "sberbank",
        "paymentOption": "SBP_QR",
        "paymentMethodName": "Сбербанк",
        "requisites": {"requisites": NSPK, "holder": "IVAN"},
        "qrCodeLink": NSPK,
        "isActive": True,
    }
    deal.update(deal_extra)
    return {
        "id": "inv-1",
        "internalId": "pay-1",
        "status": "new",
        "invoiceUrl": PAGE,
        "deals": [deal],
    }


class TriadaLinkTests(SimpleTestCase):
    def test_qr_link_wins(self):
        payload = _invoice()
        self.assertEqual(triada_payment_link(payload), NSPK)
        req = triada_map_requisite(payload)
        self.assertEqual(req["payment_form_url"], NSPK)
        self.assertEqual(req["qr_payload"], NSPK)
        self.assertEqual(req["owner"], "IVAN")
        self.assertEqual(req["bank"], "Сбербанк")

    def test_invoice_url_when_deal_has_no_link(self):
        payload = _invoice(qrCodeLink=None, requisites={"requisites": "+79990001122", "holder": "IVAN"})
        self.assertEqual(triada_payment_link(payload), PAGE)

    def test_empty_without_deal_link(self):
        self.assertEqual(triada_payment_link({"id": "inv-1", "deals": []}), "")
        self.assertEqual(triada_map_requisite({"id": "inv-1", "deals": []}), {})


class TriadaSignatureTests(SimpleTestCase):
    def test_signature_matches_docs(self):
        secret = "shop-secret"
        body = '{"amount":"100"}'
        url = "https://api.triada.cloud/api/merchant/invoices"
        expected = base64.b64encode(
            hmac.new(secret.encode(), f"POST{url}{body}".encode(), hashlib.sha1).digest()
        ).decode()
        self.assertEqual(triada_signature("POST", url, body, secret), expected)

    def test_paid_is_success_and_expired_is_fail(self):
        self.assertEqual(triada_webhook_outcome({"status": "paid"}), "success")
        self.assertEqual(triada_webhook_outcome({"status": "new", "deal": {"status": "completed"}}), "success")
        self.assertEqual(triada_webhook_outcome({"status": "expired"}), "fail")
        self.assertEqual(triada_webhook_outcome({"status": "new"}), None)


class TriadaDepositRedirectTests(SimpleTestCase):
    def test_nspk_deposit_redirects_to_triada_link(self):
        pay_in = SimpleNamespace(id="11111111-1111-1111-1111-111111111111", payment_system=SimpleNamespace(name="NSPKQR"))
        with patch("payments.integrations.melbet.services.generate_link", return_value="https://pay.avapay.net/x"), patch(
            "payments.psp_payin.requisite_for_payin",
            return_value={"payment_form_url": NSPK},
        ):
            body = deposit_response(pay_in)
        self.assertEqual(body["redirect_url"], NSPK)
        self.assertEqual(body["destination_account_number"], NSPK)


class TriadaCreateBodyTests(SimpleTestCase):
    @override_settings(
        TRIADA_API_KEY="api-key",
        TRIADA_SECRET="shop-secret",
        TRIADA_API_BASE="https://api.triada.cloud",
        TRIADA_PAYMENT_OPTION="SBP_QR",
        PUBLIC_API_URL="https://api.avapay.net",
    )
    def test_create_posts_sbp_qr_and_signed_headers(self):
        from payments.triada_client import triada_create_invoice

        captured = {}

        class _Resp:
            status_code = 200

            def json(self):
                return _invoice()

        def fake_post(url, data=None, headers=None, timeout=None):
            captured["url"] = url
            captured["data"] = data
            captured["headers"] = headers
            return _Resp()

        pay_in = SimpleNamespace(id="pay-1", amount=Decimal("2500.00"), client=SimpleNamespace(client_id="u-1"))
        with patch("payments.triada_client.requests.post", side_effect=fake_post):
            invoice = triada_create_invoice(pay_in, notification_token="notify-token")
        self.assertEqual(invoice["id"], "inv-1")
        self.assertEqual(captured["url"], "https://api.triada.cloud/api/merchant/invoices")
        self.assertEqual(captured["headers"]["X-Identity"], "api-key")
        raw = captured["data"].decode()
        self.assertIn('"paymentOption":"SBP_QR"', raw)
        self.assertIn('"startDeal":true', raw)
        self.assertEqual(
            captured["headers"]["X-Signature"],
            triada_signature("POST", captured["url"], raw, "shop-secret"),
        )


class TriadaPaymentPageRedirectTests(TestCase):
    def test_nspk_pay_page_redirects_to_triada_link(self):
        from basics.models import Balance, Currency, PaymentSystem
        from merchant.models import Merchant
        from payments.models import PayIn, PayInStatus, TriadaPayInSession
        from payments.payment_page import payment_page

        rub = Currency.objects.create(name="Ruble", symbol="RUB")
        ps = PaymentSystem.objects.create(
            name="NSPKQR",
            currency=rub,
            required_fields={"qr_payload": {}},
            usdt_exchange_rate=Decimal("90"),
        )
        user = User.objects.create_user(username="1xbet-triada", password="x")
        merchant = Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        status = PayInStatus.objects.create(name="In Progress")
        pay_in = PayIn.objects.create(
            id=uuid4(),
            amount=Decimal("2500"),
            currency=rub,
            payment_system=ps,
            merchant_order_id="triada-redirect",
            callback_url="https://merchant.example/cb",
            status=status,
            merchant=merchant,
        )
        TriadaPayInSession.objects.create(
            pay_in=pay_in,
            external_id=str(pay_in.id),
            provider_invoice_id="inv-1",
            create_response=_invoice(),
        )
        response = payment_page(RequestFactory().get(f"/{pay_in.id}/"), pay_in.id)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], NSPK)
