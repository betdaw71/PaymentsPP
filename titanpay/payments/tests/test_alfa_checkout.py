from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from merchant.page_settings import payment_page_template
from payments.alfa_checkout import (
    build_alfa_checkout,
    build_alfa_deeplinks,
    format_phone,
    is_alfa_payment_system,
    uses_alfa_page,
)


class AlfaCheckoutTests(SimpleTestCase):
    def test_deeplinks_match_alfapay_phone_transfer(self):
        links = build_alfa_deeplinks(phone="+992-78-114-0792", amount="4130.00")
        self.assertEqual(
            links,
            [
                "alfabank://external_phone_transfer?recipientPhoneNumber=992781140792&amount=4130",
                "intent://alfabank/external_phone_transfer?recipientPhoneNumber=992781140792&amount=4130",
                "bank100000000008://external_phone_transfer?recipientPhoneNumber=992781140792&amount=4130",
                "intent://bank100000000008/external_phone_transfer?recipientPhoneNumber=992781140792&amount=4130",
            ],
        )
        self.assertEqual(format_phone("992900123456"), "+992-90-012-3456")

    def test_checkout_contains_vasl_steps_and_qr(self):
        checkout = build_alfa_checkout(
            amount="4130",
            phone="992900123456",
            owner="IVAN IVANOV",
            bank="Vasl",
            page_url="https://avapay.cc/preview/payment-page/alfa/",
            invoice_id="preview",
        )
        self.assertEqual(checkout["country"], "Таджикистан")
        self.assertEqual(checkout["amount_label"], "4 130 ₽")
        self.assertEqual(checkout["phone_display"], "+992-90-012-3456")
        self.assertEqual(len(checkout["deeplinks"]), 4)
        self.assertTrue(checkout["qr_image"].startswith("data:image/png;base64,"))
        self.assertIn("Vasl", checkout["steps"][6])

    def test_alfa_method_uses_new_page_on_auto_design(self):
        self.assertTrue(is_alfa_payment_system("Alfa-Bank"))
        self.assertTrue(is_alfa_payment_system("Альфа-Банк"))
        pay_in = SimpleNamespace(
            merchant=SimpleNamespace(payment_page_design=""),
            payment_system=SimpleNamespace(name="Alfabank"),
            order=None,
        )
        with patch("merchant.page_settings.solution_for_payin", return_value=None), patch(
            "merchant.page_settings.default_design", return_value="auto"
        ):
            self.assertTrue(uses_alfa_page(pay_in))
            self.assertEqual(payment_page_template(pay_in), "payment_page/pay_alfa.html")
        self.assertFalse(uses_alfa_page(pay_in, "classic"))
        self.assertTrue(uses_alfa_page(pay_in, "alfa"))
