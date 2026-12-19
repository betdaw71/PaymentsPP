from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from payments.integrations.express.models import ExpressMethod
from payments.integrations.express.services import _credentials_from_payin


class ExpressCredentialsFromPayinTest(SimpleTestCase):
    @patch("payments.psp_payin.requisite_for_payin")
    def test_defaults_bank_and_owner_for_transgran(self, req):
        req.return_value = {"phone": "+998901112233"}
        method = SimpleNamespace(
            kind=ExpressMethod.KIND_TRANSGRAN,
            payment_system_name="Ozon",
            cross_border_currency="UZS",
        )
        pay_in = SimpleNamespace(order=None)
        creds, bank, owner, country = _credentials_from_payin(pay_in, method)
        self.assertEqual(creds, "+998901112233")
        self.assertEqual(bank, "Ozon")
        self.assertEqual(owner, "Recipient")
        self.assertEqual(country, "Uzbekistan")

    @patch("payments.psp_payin.requisite_for_payin")
    def test_missing_phone_and_card_returns_none(self, req):
        req.return_value = {"payment_form_url": "https://pay.example/ozon"}
        method = SimpleNamespace(
            kind=ExpressMethod.KIND_TRANSGRAN,
            payment_system_name="Ozon",
            cross_border_currency="UZS",
        )
        pay_in = SimpleNamespace(order=None)
        self.assertIsNone(_credentials_from_payin(pay_in, method))
