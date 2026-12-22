from types import SimpleNamespace
from unittest.mock import patch

import phonenumbers
from django.test import SimpleTestCase

from payments.integrations.express.models import ExpressMethod
from payments.integrations.express.services import _credentials_from_payin, _synthetic


def _luhn_ok(number: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(number)):
        digit = int(char)
        if index % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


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

    def _psp_payin(self, *, phone="", card="", owner="Patriot Local KZT PHONEKZT"):
        trader = SimpleNamespace(user=SimpleNamespace(username="patriot_local_kzt"))
        group = SimpleNamespace(owner=owner, trader=trader)
        details = SimpleNamespace(phone=phone, card_number=card, bank_name="", group=group)
        return SimpleNamespace(order=SimpleNamespace(payment_details=details))

    @patch("payments.psp_payin.is_psp_trader", return_value=True)
    @patch("payments.psp_payin.requisite_for_payin")
    def test_psp_phone_comes_from_provider_not_stub(self, req, _psp):
        req.return_value = {
            "phone": "+77015550101",
            "owner": "Provider Recipient",
            "bank": "Kaspi Bank",
        }
        method = SimpleNamespace(
            kind=ExpressMethod.KIND_SBP,
            payment_system_name="PHONEKZT",
            cross_border_currency="",
            currency="KZT",
        )
        creds, bank, owner, _country = _credentials_from_payin(
            self._psp_payin(phone="+74600768478"),
            method,
        )
        self.assertEqual(creds, "+77015550101")
        self.assertEqual(bank, "Kaspi Bank")
        self.assertEqual(owner, "Provider Recipient")

    @patch("payments.psp_payin.is_psp_trader", return_value=True)
    @patch("payments.psp_payin.requisite_for_payin")
    def test_psp_card_comes_from_provider_not_stub(self, req, _psp):
        req.return_value = {"card_number": "4400123412341234", "owner": "Provider Recipient"}
        method = SimpleNamespace(
            kind=ExpressMethod.KIND_CARD,
            payment_system_name="C2C",
            cross_border_currency="",
            currency="KZT",
        )
        creds, _bank, owner, _country = _credentials_from_payin(
            self._psp_payin(card="4400000000000000", owner="Patriot Local KZT C2C"),
            method,
        )
        self.assertEqual(creds, "4400123412341234")
        self.assertEqual(owner, "Provider Recipient")

    @patch("payments.psp_payin.is_psp_trader", return_value=True)
    @patch("payments.psp_payin.requisite_for_payin", return_value=None)
    def test_psp_without_provider_requisite_does_not_send_stub(self, _req, _psp):
        method = SimpleNamespace(
            kind=ExpressMethod.KIND_SBP,
            payment_system_name="PHONEKZT",
            cross_border_currency="",
            currency="KZT",
        )
        self.assertIsNone(_credentials_from_payin(self._psp_payin(phone="+74600768478"), method))

    @patch("payments.psp_payin.is_psp_trader", return_value=False)
    @patch("payments.psp_payin.requisite_for_payin", return_value=None)
    def test_human_trader_still_uses_own_requisite(self, _req, _psp):
        method = SimpleNamespace(
            kind=ExpressMethod.KIND_SBP,
            payment_system_name="SBP",
            cross_border_currency="",
            currency="RUB",
        )
        creds, _bank, owner, _country = _credentials_from_payin(
            self._psp_payin(phone="+79991234567", owner="Live Trader"),
            method,
        )
        self.assertEqual(creds, "+79991234567")
        self.assertEqual(owner, "Live Trader")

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


class ExpressSyntheticCredentialsTest(SimpleTestCase):
    def test_tbank_test_phone_is_digits_for_hex_order_ids(self):
        method = SimpleNamespace(
            kind=ExpressMethod.KIND_TRANSGRAN,
            payment_system_name="TBank",
            cross_border_currency="UZS",
        )
        order_ids = (
            "6d9a0c9ce8aa2f6df36f296cdc3c4bf8",
            "9d646d7b968e7d05b38b128270a560e3",
            "0e4aa810260d98eaeea4bd696abe17e3",
            "17bc70d6e6904b9f824870c2345a94a6",
            "ce3cee8e4922d70b9164837e44433182",
            "3ed4c7942ca1f8c80b18a3afee67a4bf",
        )
        for order_id in order_ids:
            details = _synthetic(order_id, method)
            credentials = details["credentials"]
            self.assertTrue(credentials.startswith("+99890"), credentials)
            self.assertTrue(credentials[1:].isdigit(), credentials)
            self.assertEqual(len(credentials), 13)
            self.assertEqual(details["recipient_country"], "Uzbekistan")
            parsed = phonenumbers.parse(credentials, None)
            self.assertTrue(phonenumbers.is_valid_number(parsed), credentials)
            self.assertEqual(phonenumbers.region_code_for_number(parsed), "UZ")

    def test_other_test_phones_are_valid_for_their_country(self):
        cases = (
            (ExpressMethod.KIND_SBP, "", "", "+7999", "RU", 12),
            (ExpressMethod.KIND_TRANSGRAN, "PSB", "TJS", "+99290", "TJ", 13),
            (ExpressMethod.KIND_TRANSGRAN, "Ozon", "BRL", "+55119", "BR", 14),
            (ExpressMethod.KIND_TRANSGRAN, "Ozon", "VND", "+8490", "VN", 12),
        )
        order_id = "6d9a0c9ce8aa2f6df36f296cdc3c4bf8"
        for kind, bank, geo, prefix, region, length in cases:
            method = SimpleNamespace(kind=kind, payment_system_name=bank, cross_border_currency=geo)
            credentials = _synthetic(order_id, method)["credentials"]
            self.assertTrue(credentials.startswith(prefix), credentials)
            self.assertTrue(credentials[1:].isdigit(), credentials)
            self.assertEqual(len(credentials), length)
            parsed = phonenumbers.parse(credentials, None)
            self.assertTrue(phonenumbers.is_valid_number(parsed), credentials)
            self.assertEqual(phonenumbers.region_code_for_number(parsed), region)

    def test_card_test_credentials_are_digits(self):
        method = SimpleNamespace(
            kind=ExpressMethod.KIND_CARD,
            payment_system_name="C2C",
            cross_border_currency="",
        )
        credentials = _synthetic("6d9a0c9ce8aa2f6df36f296cdc3c4bf8", method)["credentials"]
        self.assertTrue(credentials.isdigit(), credentials)
        self.assertEqual(len(credentials), 16)
        self.assertTrue(credentials.startswith("2200"))
        self.assertTrue(_luhn_ok(credentials), credentials)

    def test_kzt_card_and_phone_credentials(self):
        card = _synthetic(
            "6d9a0c9ce8aa2f6df36f296cdc3c4bf8",
            SimpleNamespace(
                kind=ExpressMethod.KIND_CARD,
                payment_system_name="C2CKZT",
                cross_border_currency="",
                currency="KZT",
            ),
        )["credentials"]
        self.assertTrue(card.isdigit(), card)
        self.assertEqual(len(card), 16)
        self.assertTrue(card.startswith("4400"))
        self.assertEqual(_luhn_ok(card), True)
        transgran = _synthetic(
            "de729743a6cba176165d0cc936278f3d",
            SimpleNamespace(
                kind=ExpressMethod.KIND_TRANSGRAN,
                payment_system_name="C2CKZT",
                cross_border_currency="",
                currency="KZT",
            ),
        )
        self.assertEqual(transgran["bank_name"], "Kaspi Bank")
        self.assertEqual(transgran["recipient_name"], "Test Recipient")
        self.assertEqual(transgran["recipient_country"], "Kazakhstan")
        self.assertTrue(transgran["credentials"].startswith("4400"))
        self.assertTrue(_luhn_ok(transgran["credentials"]), transgran["credentials"])
        phone = _synthetic(
            "6d9a0c9ce8aa2f6df36f296cdc3c4bf8",
            SimpleNamespace(
                kind=ExpressMethod.KIND_SBP,
                payment_system_name="PHONEKZT",
                cross_border_currency="",
                currency="KZT",
            ),
        )["credentials"]
        self.assertTrue(phone.startswith("+7701"), phone)
        parsed = phonenumbers.parse(phone, None)
        self.assertTrue(phonenumbers.is_valid_number(parsed), phone)
        self.assertEqual(phonenumbers.region_code_for_number(parsed), "KZ")
