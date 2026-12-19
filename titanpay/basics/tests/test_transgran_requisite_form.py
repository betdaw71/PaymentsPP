"""Форма группы PSB / Uralsib / Gazprombank / Ozon: трансгран, гео и банк на группе."""
from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from basics.models import PaymentSystem
from basics.utils import check_pd_data
from basics.views import _pd_fields_for_payment_system
from payments.serializers import take_cross_border_currency
from trade.routing.transgran_requisite import (
    apply_group_transgran_fields,
    apply_transgran_fields,
    group_form_schema,
    stamp_detail_from_group,
)


class _PS:
    def __init__(self, name):
        self.name = name


class _Group:
    def __init__(self, *, transgran=False, geo="", bank=None, ps="PSB"):
        self.transgran = transgran
        self.transgran_geo = geo
        self.bank_name = bank
        self.payment_system = _PS(ps)


class TransgranFormSchemaTest(SimpleTestCase):
    def test_sender_methods_keep_card_and_phone_on_requisite(self):
        for name in ("PSB", "Uralsib", "Gazprombank", "Ozon"):
            fields = _pd_fields_for_payment_system(PaymentSystem(name=name, required_fields={}))
            self.assertIn("card_number", fields)
            self.assertIn("phone", fields)
            self.assertFalse(fields["phone"]["unique"])
            self.assertNotIn("transgran", fields)
            self.assertNotIn("transgran_geo", fields)
            self.assertNotIn("bank_name", fields)

    def test_group_schema_exposes_geo_and_banks(self):
        schema = group_form_schema()
        self.assertIn("TJS", schema["geo_options"])
        self.assertIn("Vasl Bank", schema["banks_by_geo"]["TJS"])

    def test_c2c_schema_has_no_transgran_toggle(self):
        fields = _pd_fields_for_payment_system(
            PaymentSystem(name="C2C", required_fields={"card_number": {}})
        )
        self.assertNotIn("transgran", fields)


class TransgranValidationTest(SimpleTestCase):
    def test_group_transgran_requires_geo_and_bank(self):
        with self.assertRaises(ValidationError):
            apply_group_transgran_fields({"transgran": True}, "PSB")

    def test_group_transgran_keeps_matching_bank(self):
        data = apply_group_transgran_fields(
            {
                "transgran": True,
                "transgran_geo": "tjs",
                "bank_name": "Vasl Bank",
            },
            "Uralsib",
        )
        self.assertTrue(data["transgran"])
        self.assertEqual(data["transgran_geo"], "TJS")
        self.assertEqual(data["bank_name"], "Vasl Bank")

    def test_bank_must_belong_to_geo(self):
        with self.assertRaises(ValidationError):
            apply_group_transgran_fields(
                {
                    "transgran": True,
                    "transgran_geo": "UZS",
                    "bank_name": "Vasl Bank",
                },
                "Gazprombank",
            )

    def test_requisite_requires_card_or_phone(self):
        with self.assertRaises(ValidationError):
            apply_transgran_fields({"bank_name": "Vasl Bank"}, "PSB")

    def test_stamp_copies_group_settings_onto_detail(self):
        data = stamp_detail_from_group(
            {"phone": "+992901234567"},
            _Group(transgran=True, geo="TJS", bank="Dushanbe City Bank"),
        )
        self.assertTrue(data["transgran"])
        self.assertEqual(data["transgran_geo"], "TJS")
        self.assertEqual(data["bank_name"], "Dushanbe City Bank")

    def test_check_pd_data_accepts_phone_requisite(self):
        data = check_pd_data(
            {
                "phone": "+992901234567",
                "card_number": "",
            },
            ps_name="PSB",
        )
        self.assertEqual(data["phone"], "+992901234567")
        self.assertTrue(data["deposit_number"])


class CrossBorderGeoValidationTest(SimpleTestCase):
    def test_psb_accepts_tjs_and_rejects_unknown_geo(self):
        self.assertEqual(
            take_cross_border_currency({"cross_border_currency": "tjs"}, _PS("PSB")),
            "TJS",
        )
        self.assertEqual(take_cross_border_currency({}, _PS("PSB")), "")
        with self.assertRaises(ValidationError):
            take_cross_border_currency({"cross_border_currency": "XXX"}, _PS("PSB"))
