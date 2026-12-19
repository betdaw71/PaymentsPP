"""Форма реквизита PSB / Uralsib / Gazprombank / Ozon: трансгран, гео, банк."""
from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from basics.models import PaymentSystem
from basics.utils import check_pd_data
from basics.views import _pd_fields_for_payment_system
from payments.serializers import take_cross_border_currency
from trade.routing.transgran_requisite import apply_transgran_fields


class _PS:
    def __init__(self, name):
        self.name = name


class TransgranFormSchemaTest(SimpleTestCase):
    def test_sender_methods_expose_transgran_toggle(self):
        for name in ("PSB", "Uralsib", "Gazprombank", "Ozon"):
            fields = _pd_fields_for_payment_system(PaymentSystem(name=name, required_fields={}))
            self.assertEqual(fields["transgran"]["type"], "bool")
            self.assertEqual(fields["transgran_geo"]["type"], "select")
            self.assertIn("TJS", fields["transgran_geo"]["options"])
            self.assertEqual(fields["transgran_geo"]["show_if"], {"transgran": True})
            self.assertEqual(fields["bank_name"]["options_from"], "transgran_geo")
            self.assertIn("Vasl Bank", fields["bank_name"]["options_by"]["TJS"])
            self.assertIn("card_number", fields)
            self.assertIn("phone", fields)

    def test_c2c_schema_has_no_transgran_toggle(self):
        fields = _pd_fields_for_payment_system(
            PaymentSystem(name="C2C", required_fields={"card_number": {}})
        )
        self.assertNotIn("transgran", fields)


class TransgranValidationTest(SimpleTestCase):
    def test_enabled_transgran_requires_geo_bank_and_requisite(self):
        with self.assertRaises(ValidationError):
            apply_transgran_fields({"transgran": True, "phone": "+992901234567"}, "PSB")

    def test_enabled_transgran_keeps_matching_bank(self):
        data = apply_transgran_fields(
            {
                "transgran": True,
                "transgran_geo": "tjs",
                "bank_name": "Vasl Bank",
                "phone": "+992901234567",
            },
            "Uralsib",
        )
        self.assertTrue(data["transgran"])
        self.assertEqual(data["transgran_geo"], "TJS")
        self.assertEqual(data["bank_name"], "Vasl Bank")

    def test_bank_must_belong_to_geo(self):
        with self.assertRaises(ValidationError):
            apply_transgran_fields(
                {
                    "transgran": True,
                    "transgran_geo": "UZS",
                    "bank_name": "Vasl Bank",
                    "phone": "+998901234567",
                },
                "Gazprombank",
            )

    def test_check_pd_data_accepts_transgran_detail(self):
        data = check_pd_data(
            {
                "transgran": True,
                "transgran_geo": "TJS",
                "bank_name": "Dushanbe City Bank",
                "phone": "+992901234567",
                "card_number": "",
            },
            ps_name="PSB",
        )
        self.assertEqual(data["transgran_geo"], "TJS")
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
