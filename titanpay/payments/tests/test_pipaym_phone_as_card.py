"""pipaym получает телефон ещё и в card_number, остальные мерчанты — нет."""
from django.test import SimpleTestCase, override_settings

from payments.serializers import copy_pipaym_phone_to_card, merchant_payin_payment_details


class _User:
    def __init__(self, username):
        self.username = username


class _Merchant:
    def __init__(self, username):
        self.user = _User(username)


class _PS:
    def __init__(self, name):
        self.name = name


class _Group:
    def __init__(self):
        self.owner = "IVAN IVANOV"
        self.payment_system = _PS("Vasl Bank")


class _Detail:
    def __init__(self, phone, card=""):
        self.phone = phone
        self.card_number = card
        self.bank_name = None
        self.group = _Group()


class _Order:
    def __init__(self, detail):
        self.payment_details = detail


class _PayIn:
    def __init__(self, username, detail):
        self.merchant = _Merchant(username)
        self.order = _Order(detail)
        self.payment_system = _PS("PSB")


class PipaymPhoneAsCardTests(SimpleTestCase):
    def test_pipaym_gets_phone_in_card_number(self):
        details = copy_pipaym_phone_to_card(
            _PayIn("pipaym", _Detail("+992918518283")),
            {"phone": "+992918518283", "owner": "IVAN IVANOV", "bank": "Vasl Bank"},
        )
        self.assertEqual(details["phone"], "+992918518283")
        self.assertEqual(details["card_number"], "+992918518283")

    def test_other_merchant_keeps_phone_only(self):
        details = copy_pipaym_phone_to_card(
            _PayIn("melbet", _Detail("+992918518283")),
            {"phone": "+992918518283", "owner": "IVAN IVANOV"},
        )
        self.assertNotIn("card_number", details)

    def test_existing_card_is_not_replaced(self):
        details = copy_pipaym_phone_to_card(
            _PayIn("pipaym", _Detail("+992918518283", "5058270012345678")),
            {"phone": "+992918518283", "card_number": "5058270012345678"},
        )
        self.assertEqual(details["card_number"], "5058270012345678")

    def test_merchant_details_for_pipaym_psb_include_both_fields(self):
        from unittest.mock import patch

        pay_in = _PayIn("PiPayM", _Detail("+992918518283"))
        with patch("payments.psp_payin.requisite_for_payin", return_value=None), patch(
            "payments.psp_payin.payin_requires_psp_api_requisites", return_value=False
        ):
            data = merchant_payin_payment_details(pay_in)
        self.assertEqual(data["phone"], "+992918518283")
        self.assertEqual(data["card_number"], "+992918518283")
        self.assertEqual(data["bank"], "Vasl Bank")

    @override_settings(PIPAYM_PHONE_AS_CARD_MERCHANTS="")
    def test_empty_setting_disables_the_copy(self):
        details = copy_pipaym_phone_to_card(
            _PayIn("pipaym", _Detail("+992918518283")),
            {"phone": "+992918518283"},
        )
        self.assertNotIn("card_number", details)
