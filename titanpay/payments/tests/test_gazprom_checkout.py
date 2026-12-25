from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from merchant.page_settings import payment_page_template
from payments.gazprom_checkout import (
    build_gazprom_checkout,
    is_gazprom_payment_system,
    recipient_bank_key,
    uses_gazprom_page,
)


class GazpromCheckoutTests(SimpleTestCase):
    def test_recipient_bank_selects_instruction_set(self):
        self.assertEqual(recipient_bank_key("НБКО Васл"), "vasl")
        self.assertEqual(recipient_bank_key("Матин"), "matin")
        self.assertEqual(recipient_bank_key("Dushanbe City Bank"), "dushanbe")

        vasl = build_gazprom_checkout(amount="600", phone="992381636325", bank="Васл банк")
        self.assertEqual(vasl["flow"], "gazprom_vasl")
        self.assertEqual(vasl["steps"][4]["src"], "gazprom-vasl-step-5.jpg")
        self.assertEqual(vasl["phone_display"], "+992381636325")
        self.assertTrue(any(item["url"].startswith("bank100000000001://") for item in vasl["candidates"]))

    def test_gazprom_method_uses_new_page_on_auto_design(self):
        self.assertTrue(is_gazprom_payment_system("Gazprombank"))
        self.assertTrue(is_gazprom_payment_system("Газпромбанк"))
        pay_in = SimpleNamespace(
            merchant=SimpleNamespace(payment_page_design=""),
            payment_system=SimpleNamespace(name="Gazprombank"),
            pipay_session=None,
            order=None,
        )
        with patch("merchant.page_settings.solution_for_payin", return_value=None), patch(
            "merchant.page_settings.default_design", return_value="auto"
        ):
            self.assertTrue(uses_gazprom_page(pay_in))
            self.assertEqual(payment_page_template(pay_in), "payment_page/pay_gazprom.html")
        self.assertFalse(uses_gazprom_page(pay_in, "classic"))
