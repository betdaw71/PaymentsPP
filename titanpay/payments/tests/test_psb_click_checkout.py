from django.test import RequestFactory, SimpleTestCase

from payments.payment_page import payment_page_preview, preview_payload
from payments.psb_click_checkout import (
    android_intent,
    build_psb_click_checkout,
    phone_deeplinks,
)


class PsbClickCheckoutTests(SimpleTestCase):
    def test_phone_deeplink_opens_psb_transborder_form(self):
        links = phone_deeplinks("992900123456", "711", "НБКО Васл")
        self.assertTrue(links)
        self.assertEqual(
            links[0],
            "psbmobile://auth/msOperations/210001"
            "?ForeignBankId=200000000032&RecipientPhoneNumber=992900123456",
        )
        self.assertIn("operations/17850?1=992900123456&5=711", links[3])
        self.assertTrue(links[-1].startswith("bank100000000010://"))
        intent = android_intent(links[0])
        self.assertIn("scheme=psbmobile", intent)
        self.assertIn("package=logo.com.mbanking", intent)

    def test_checkout_builds_qr_and_instruction_steps(self):
        checkout = build_psb_click_checkout(
            amount="711.00",
            phone="+992 90 012 34 56",
            bank="Vasl Bank",
            owner="IVAN IVANOV",
        )
        self.assertEqual(checkout["amount_label"], "711 ₽")
        self.assertEqual(checkout["fields"][0]["value"], "+992 90 012 3456")
        self.assertEqual(checkout["fields"][0]["copy"], "992900123456")
        self.assertEqual(checkout["bank"], "НБКО Васл")
        self.assertTrue(checkout["qr_image"].startswith("data:image/png;base64,"))
        self.assertEqual(checkout["qr_value"], checkout["ios_url"])
        self.assertIn("Дарение", " ".join(step["text"] for step in checkout["steps"]))
        self.assertEqual(checkout["steps"][0]["image"], "/instructions/psb-vasl-1.png")
        self.assertGreaterEqual(len(checkout["steps"]), 10)

    def test_preview_renders_checkout(self):
        payload = preview_payload("psb-qr")
        self.assertEqual(payload["click_checkout"]["sender"], "psb")
        self.assertTrue(payload["click_checkout"]["qr_image"].startswith("data:image/png;base64,"))

        request = RequestFactory().get("/preview/payment-page/psb-qr/")
        response = payment_page_preview(request, design="psb-qr")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn("click_checkout", body)
        self.assertIn("Пошаговая инструкция", body)
        self.assertIn("Оплатить в ПСБ", body)
        self.assertIn("psb-vasl-1.png", body)
